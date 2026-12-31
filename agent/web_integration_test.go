//go:build webintegration

package main

// End to end test of web hosting against a real Docker daemon, a real Caddy and
// Let's Encrypt staging. It needs a node whose public address the test domain points
// to, with ports 80 and 443 free. Everything it creates carries the ewtest prefix and
// is removed at the end, even after a failure.
//
// Build:  go test -c -tags webintegration -o web.test .
// Run as the agent user (member of the docker group):
//
//	EWTEST_DOMAIN=test.example.com EWTEST_BIND_IP=203.0.113.10 \
//	EWTEST_DIR=/tmp/ewtest-web EWTEST_PROXY_IMAGE=caddy:2.11.9-alpine@sha256:... \
//	EWTEST_WEB_IMAGE=nginxinc/nginx-unprivileged:1.27-alpine \
//	./web.test -test.run TestWebHostingIntegration -test.v -test.timeout 20m
//
// EWTEST_HOLD=<file> pauses after the certificate is issued until the file is
// removed, so the node can be checked from outside.

import (
	"context"
	"crypto/tls"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/netip"
	"os"
	"os/exec"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

const (
	ewtestProxy  = "ewtest-proxy"
	ewtestServer = "ewtest-web1"
	ewtestProbe  = "ewtest-probe"
)

func envOrSkip(t *testing.T, key string) string {
	v := os.Getenv(key)
	if v == "" {
		t.Skipf("%s is not set", key)
	}
	return v
}

func dockerOut(t *testing.T, args ...string) string {
	t.Helper()
	out, err := exec.Command("docker", args...).CombinedOutput()
	if err != nil {
		t.Fatalf("docker %s: %v: %s", strings.Join(args, " "), err, out)
	}
	return strings.TrimSpace(string(out))
}

func inspectJSON(t *testing.T, kind, name string, v any) {
	t.Helper()
	if err := json.Unmarshal([]byte(dockerOut(t, kind, "inspect", name)), v); err != nil {
		t.Fatal(err)
	}
}

type inspectedContainer struct {
	Config struct {
		Labels map[string]string
	}
	HostConfig struct {
		CapDrop      []string
		CapAdd       []string
		SecurityOpt  []string
		PortBindings map[string][]struct{ HostIP, HostPort string }
	}
	NetworkSettings struct {
		Networks map[string]struct{ IPAddress string }
	}
}

type inspectedNetwork struct {
	Internal bool
	Labels   map[string]string
	IPAM     struct {
		Config []struct{ Subnet string }
	}
}

// ewtestCleanup removes everything the test may have created. Each step ignores
// errors, so it also works on a half finished run.
func ewtestCleanup(dir string) {
	rm := func(args ...string) { _ = exec.Command("docker", args...).Run() }
	rm("rm", "-f", ewtestProbe)
	rm("rm", "-f", ewtestServer)
	rm("rm", "-f", ewtestProxy)
	rm("network", "rm", webNetworkName(ewtestServer))
	rm("network", "rm", ewtestProxy)
	if dir != "" && strings.HasPrefix(dir, "/tmp/ewtest") {
		_ = os.RemoveAll(dir)
	}
}

// publicClient talks to the node's public address with the given SNI. The staging
// certificate is not trusted, so the chain is checked by hand in the test.
func publicClient(bindIP string, keepAlive bool) *http.Client {
	dialer := &net.Dialer{Timeout: 5 * time.Second}
	return &http.Client{
		Timeout: 10 * time.Second,
		Transport: &http.Transport{
			DialContext: func(ctx context.Context, network, addr string) (net.Conn, error) {
				_, port, _ := net.SplitHostPort(addr)
				return dialer.DialContext(ctx, network, net.JoinHostPort(bindIP, port))
			},
			TLSClientConfig:   &tls.Config{InsecureSkipVerify: true},
			DisableKeepAlives: !keepAlive,
		},
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
}

func TestWebHostingIntegration(t *testing.T) {
	domain := envOrSkip(t, "EWTEST_DOMAIN")
	bindIP := envOrSkip(t, "EWTEST_BIND_IP")
	dir := envOrSkip(t, "EWTEST_DIR")
	proxyImage := envOrSkip(t, "EWTEST_PROXY_IMAGE")
	webImage := envOrSkip(t, "EWTEST_WEB_IMAGE")
	if !strings.HasPrefix(dir, "/tmp/ewtest") {
		t.Fatal("EWTEST_DIR must start with /tmp/ewtest")
	}
	proxyContainerName, proxyNetworkName = ewtestProxy, ewtestProxy
	ctx := context.Background()

	ewtestCleanup(dir)
	t.Cleanup(func() {
		if os.Getenv("EWTEST_KEEP") == "1" {
			t.Log("EWTEST_KEEP=1: leaving everything in place")
			return
		}
		ewtestCleanup(dir)
	})
	if err := os.MkdirAll(dir, 0o750); err != nil {
		t.Fatal(err)
	}

	web := WebPolicy{
		Enabled:    true,
		BindIP:     bindIP,
		HTTPPort:   8080,
		HTTPSPort:  8443,
		Subnet:     netip.MustParsePrefix("10.213.0.0/16"),
		ProxyImage: proxyImage,
		ProxyCaps:  []string{"NET_BIND_SERVICE"},
		ACMECA:     "staging",
		DataDir:    dir + "/proxy",
	}
	m := newContainerManager(ContainerPolicy{AllowedImages: []string{webImage}, Web: web})
	p := newProxyManager(web)

	// Web server: created and started through the agent's own code.
	spec := ContainerSpec{Name: ewtestServer, Image: webImage, Web: true, MemoryMB: 128}
	if _, err := m.Create(ctx, spec); err != nil {
		t.Fatalf("create: %v", err)
	}
	if err := m.Start(ctx, ewtestServer); err != nil {
		t.Fatalf("start: %v", err)
	}
	webNet := webNetworkName(ewtestServer)

	t.Run("web server has no published ports and two networks", func(t *testing.T) {
		var c []inspectedContainer
		inspectJSON(t, "container", ewtestServer, &c)
		if len(c[0].HostConfig.PortBindings) != 0 {
			t.Errorf("published ports: %v", c[0].HostConfig.PortBindings)
		}
		if out := dockerOut(t, "port", ewtestServer); out != "" {
			t.Errorf("docker port shows %q", out)
		}
		nets := c[0].NetworkSettings.Networks
		if len(nets) != 2 {
			t.Errorf("networks: %v", nets)
		}
		if _, ok := nets[serverNetworkName]; !ok {
			t.Errorf("not in %s: %v", serverNetworkName, nets)
		}
		if _, ok := nets[webNet]; !ok {
			t.Errorf("not in %s: %v", webNet, nets)
		}
		var n []inspectedNetwork
		inspectJSON(t, "network", webNet, &n)
		sub := netip.MustParsePrefix(n[0].IPAM.Config[0].Subnet)
		if !n[0].Internal || sub.Bits() != 29 || !web.Subnet.Contains(sub.Addr()) || n[0].Labels[webLabel] != "true" {
			t.Errorf("web network: %+v", n[0])
		}
		t.Logf("web network %s subnet %s, server networks %v", webNet, sub, nets)
	})

	// Proxy: proxy.apply creates it on first use.
	res, err := p.Apply(ctx, ProxyConfig{Domains: []ProxyRoute{{Domain: domain, Server: ewtestServer, Port: 8080}}})
	if err != nil {
		t.Fatalf("apply: %v", err)
	}
	t.Logf("first apply: %v", res)

	t.Run("proxy container", func(t *testing.T) {
		var c []inspectedContainer
		inspectJSON(t, "container", ewtestProxy, &c)
		h := c[0].HostConfig
		if c[0].Config.Labels[proxyLabel] != "true" || c[0].Config.Labels[managedLabel] != "" {
			t.Errorf("labels: %v", c[0].Config.Labels)
		}
		// Docker reports added capabilities with the CAP_ prefix.
		if strings.Join(h.CapDrop, ",") != "ALL" || strings.TrimPrefix(strings.Join(h.CapAdd, ","), "CAP_") != "NET_BIND_SERVICE" {
			t.Errorf("caps: drop %v add %v", h.CapDrop, h.CapAdd)
		}
		want := map[string]string{"8080/tcp": bindIP + ":80", "8443/tcp": bindIP + ":443"}
		if len(h.PortBindings) != len(want) {
			t.Errorf("port bindings: %v", h.PortBindings)
		}
		for port, addr := range want {
			b := h.PortBindings[port]
			if len(b) != 1 || b[0].HostIP+":"+b[0].HostPort != addr {
				t.Errorf("%s: %v, want %s", port, b, addr)
			}
		}
		nets := c[0].NetworkSettings.Networks
		if _, ok := nets[webNet]; !ok {
			t.Errorf("proxy not in %s: %v", webNet, nets)
		}
		if _, ok := nets[ewtestProxy]; !ok {
			t.Errorf("proxy not in its own network: %v", nets)
		}
		if _, ok := nets[serverNetworkName]; ok {
			t.Errorf("proxy must not join %s", serverNetworkName)
		}
		cfg := dockerOut(t, "exec", ewtestProxy, "cat", proxyConfigFile)
		if !strings.Contains(cfg, domain) || !strings.Contains(cfg, ewtestServer+":8080") {
			t.Errorf("config in the container misses the route:\n%s", cfg)
		}
		t.Logf("proxy networks %v, user %s", nets, dockerOut(t, "inspect", "--format", "{{.Config.User}}", ewtestProxy))
	})

	t.Run("proxy reaches the web server over the internal network", func(t *testing.T) {
		out := dockerOut(t, "exec", ewtestProxy, "wget", "-q", "-O", "-", "-T", "5", "http://"+ewtestServer+":8080/")
		if !strings.Contains(out, "nginx") {
			t.Errorf("unexpected answer: %.200s", out)
		}
	})

	t.Run("web server is not reachable from the server network", func(t *testing.T) {
		var c []inspectedContainer
		inspectJSON(t, "container", ewtestServer, &c)
		ip := c[0].NetworkSettings.Networks[serverNetworkName].IPAddress
		out, err := exec.Command("docker", "run", "--rm", "--name", ewtestProbe, "--network", serverNetworkName,
			"--cap-drop", "ALL", "--entrypoint", "wget", webImage,
			"-q", "-O", "-", "-T", "4", "http://"+ip+":8080/").CombinedOutput()
		if err == nil {
			t.Errorf("a container in %s reached the web server at %s: %.200s", serverNetworkName, ip, out)
		}
		t.Logf("probe to %s:8080 failed as expected: %s", ip, strings.TrimSpace(string(out)))
	})

	t.Run("staging certificate is issued", func(t *testing.T) {
		deadline := time.Now().Add(4 * time.Minute)
		for {
			data, err := p.Status(ctx, 0)
			if err != nil {
				t.Fatal(err)
			}
			var e map[string]any
			for _, d := range data["domains"].([]any) {
				if m := d.(map[string]any); m["domain"] == domain {
					e = m
				}
			}
			if e != nil && e["state"] == "active" {
				if e["staging"] != true {
					t.Errorf("certificate not from staging: %v", e)
				}
				t.Logf("status: %v", e)
				break
			}
			if time.Now().After(deadline) {
				t.Fatalf("no certificate after 4 minutes, status %v", data)
			}
			time.Sleep(5 * time.Second)
		}
	})

	t.Run("https answers 200 with the staging certificate", func(t *testing.T) {
		resp, err := publicClient(bindIP, false).Get("https://" + domain + "/")
		if err != nil {
			t.Fatal(err)
		}
		body, _ := io.ReadAll(resp.Body)
		resp.Body.Close()
		if resp.StatusCode != 200 || !strings.Contains(string(body), "nginx") {
			t.Errorf("status %d body %.200s", resp.StatusCode, body)
		}
		leaf := resp.TLS.PeerCertificates[0]
		if err := leaf.VerifyHostname(domain); err != nil {
			t.Error(err)
		}
		if !strings.Contains(strings.ToUpper(leaf.Issuer.String()), "STAGING") &&
			!strings.Contains(strings.ToUpper(leaf.Issuer.String()), "FAKE") {
			t.Errorf("issuer does not look like staging: %s", leaf.Issuer)
		}
		t.Logf("issuer %s, valid until %s", leaf.Issuer, leaf.NotAfter)
	})

	t.Run("http redirects to https", func(t *testing.T) {
		resp, err := publicClient(bindIP, false).Get("http://" + domain + "/some/path?x=1")
		if err != nil {
			t.Fatal(err)
		}
		resp.Body.Close()
		loc := resp.Header.Get("Location")
		if resp.StatusCode < 300 || resp.StatusCode > 308 || loc != "https://"+domain+"/some/path?x=1" {
			t.Errorf("status %d location %q", resp.StatusCode, loc)
		}
	})

	t.Run("unknown host gets no content", func(t *testing.T) {
		req, _ := http.NewRequest("GET", "http://"+bindIP+"/", nil)
		req.Host = "not-configured.invalid"
		resp, err := publicClient(bindIP, false).Do(req)
		if err == nil {
			body, _ := io.ReadAll(resp.Body)
			resp.Body.Close()
			if strings.Contains(string(body), "nginx") {
				t.Errorf("an unknown host reached the web server: %d", resp.StatusCode)
			}
			t.Logf("unknown host: status %d", resp.StatusCode)
		}
	})

	if hold := os.Getenv("EWTEST_HOLD"); hold != "" {
		if err := os.WriteFile(hold, []byte("remove this file to continue\n"), 0o600); err == nil {
			t.Logf("holding until %s is removed", hold)
			deadline := time.Now().Add(15 * time.Minute)
			for time.Now().Before(deadline) {
				if _, err := os.Stat(hold); err != nil {
					break
				}
				time.Sleep(2 * time.Second)
			}
		}
	}

	t.Run("reload does not interrupt requests", func(t *testing.T) {
		var ok, failed atomic.Int64
		var firstErr atomic.Value
		stop := make(chan struct{})
		var wg sync.WaitGroup
		for i := 0; i < 4; i++ {
			wg.Add(1)
			go func(keep bool) {
				defer wg.Done()
				c := publicClient(bindIP, keep)
				for {
					select {
					case <-stop:
						return
					default:
					}
					resp, err := c.Get("https://" + domain + "/")
					if err == nil {
						_, _ = io.Copy(io.Discard, resp.Body)
						resp.Body.Close()
						if resp.StatusCode != 200 {
							err = fmt.Errorf("status %d", resp.StatusCode)
						}
					}
					if err != nil {
						failed.Add(1)
						firstErr.CompareAndSwap(nil, err.Error())
					} else {
						ok.Add(1)
					}
				}
			}(i%2 == 0)
		}
		extra := "ewtest-reload." + domain
		base := ProxyRoute{Domain: domain, Server: ewtestServer, Port: 8080}
		time.Sleep(2 * time.Second)
		for round := 0; round < 3; round++ {
			r1, err := p.Apply(ctx, ProxyConfig{Domains: []ProxyRoute{base, {Domain: extra, Server: ewtestServer, Port: 8080}}})
			if err != nil || r1["reloaded"] != true {
				t.Errorf("apply with extra domain: %v %v", r1, err)
			}
			time.Sleep(2 * time.Second)
			r2, err := p.Apply(ctx, ProxyConfig{Domains: []ProxyRoute{base}})
			if err != nil || r2["reloaded"] != true {
				t.Errorf("apply without extra domain: %v %v", r2, err)
			}
			time.Sleep(2 * time.Second)
		}
		close(stop)
		wg.Wait()
		t.Logf("requests during 6 reloads: %d ok, %d failed", ok.Load(), failed.Load())
		if failed.Load() != 0 || ok.Load() < 50 {
			t.Errorf("first error: %v", firstErr.Load())
		}
		var c []inspectedContainer
		inspectJSON(t, "container", ewtestProxy, &c)
		if c[0].Config.Labels[proxySpecLabel] == "" {
			t.Error("spec label missing")
		}
	})

	t.Run("apply is idempotent and keeps the container", func(t *testing.T) {
		before := dockerOut(t, "inspect", "--format", "{{.Id}} {{.State.StartedAt}}", ewtestProxy)
		if _, err := p.Apply(ctx, ProxyConfig{Domains: []ProxyRoute{{Domain: domain, Server: ewtestServer, Port: 8080}}}); err != nil {
			t.Fatal(err)
		}
		if after := dockerOut(t, "inspect", "--format", "{{.Id}} {{.State.StartedAt}}", ewtestProxy); after != before {
			t.Errorf("proxy was recreated or restarted: %s -> %s", before, after)
		}
	})

	t.Run("remove drops the web network", func(t *testing.T) {
		if err := m.Remove(ctx, ewtestServer); err != nil {
			t.Fatal(err)
		}
		if out, err := exec.Command("docker", "network", "inspect", webNet).CombinedOutput(); err == nil {
			t.Errorf("network %s still exists: %.200s", webNet, out)
		}
		if out := dockerOut(t, "inspect", "--format", "{{.State.Status}}", ewtestProxy); out != "running" {
			t.Errorf("proxy state after removing the server: %s", out)
		}
	})
}
