//go:build !windows

package main

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func proxyTestManager(t *testing.T) (*proxyManager, *fakeWebDocker) {
	f := newFakeWebDocker()
	p := &proxyManager{
		policy: testWebPolicy(t.TempDir()),
		run:    f.run,
		mkdir:  os.MkdirAll,
		uid:    999,
		gid:    987,
		now:    time.Now,
	}
	return p, f
}

func testRoutes() ProxyConfig {
	return ProxyConfig{Domains: []ProxyRoute{
		{Domain: "shop.example.com", Server: "srv-b", Port: 8080},
		{Domain: "blog.example.com", Server: "srv-a", Port: 80},
	}}
}

func TestProxyCreateArgs(t *testing.T) {
	p, _ := proxyTestManager(t)
	args := p.createArgs()
	joined := strings.Join(args, " ")
	for _, want := range []string{
		"--name epicwing-proxy",
		"--label epicwing.proxy=true",
		"--network epicwing-proxy",
		"--restart unless-stopped",
		"--user 999:987",
		"--cap-drop ALL --cap-add NET_BIND_SERVICE",
		"--security-opt no-new-privileges",
		"-p 203.0.113.10:80:8080/tcp",
		"-p 203.0.113.10:443:8443/tcp",
		"dst=/etc/epicwing-proxy,readonly",
		testProxyImage + " caddy run --config /etc/epicwing-proxy/caddy.json",
	} {
		if !strings.Contains(joined, want) {
			t.Errorf("missing %q in %q", want, joined)
		}
	}
	if strings.Contains(joined, managedLabel) {
		t.Error("the proxy must not carry the server label")
	}
	hash := specHash(args)
	if len(hash) != 16 {
		t.Fatalf("spec hash missing: %q", hash)
	}
	p.policy.ProxyImage = strings.Replace(testProxyImage, "4c6e", "5c6e", 1)
	if specHash(p.createArgs()) == hash {
		t.Fatal("a different image must give a different spec hash")
	}
	p.policy.ProxyCaps = nil
	if strings.Contains(strings.Join(p.createArgs(), " "), "--cap-add") {
		t.Fatal("no caps configured, none added")
	}
}

func TestProxyApplyFirstTimeStartsProxy(t *testing.T) {
	p, f := proxyTestManager(t)
	f.addNetwork("ew-web-srv-a", "10.213.0.0/29", map[string]string{webLabel: "true"})
	f.addNetwork("unrelated", "10.50.0.0/24", nil)
	data, err := p.Apply(context.Background(), testRoutes())
	if err != nil {
		t.Fatal(err)
	}
	if data["reloaded"] != false || data["domains"] != 2 {
		t.Fatalf("unexpected result %v", data)
	}
	if !f.proxy.running {
		t.Fatal("proxy not started")
	}
	if f.networks[proxyNetworkName][proxyLabel] != "true" {
		t.Fatal("proxy network not created")
	}
	if got := strings.Join(f.proxyNetworks(), ","); got != "epicwing-proxy,ew-web-srv-a" {
		t.Fatalf("proxy networks: %s", got)
	}
	if f.count("exec") != 0 {
		t.Fatal("a fresh proxy reads its file, no reload")
	}
	raw, err := os.ReadFile(filepath.Join(p.policy.DataDir, "etc", caddyConfigName))
	if err != nil {
		t.Fatal(err)
	}
	if !json.Valid(raw) {
		t.Fatal("caddy config is not valid JSON")
	}
	for _, d := range []string{"data/logs", "config", "etc"} {
		if _, err := os.Stat(filepath.Join(p.policy.DataDir, d)); err != nil {
			t.Errorf("directory %s missing", d)
		}
	}
}

func TestProxyApplyIsIdempotentAndReloads(t *testing.T) {
	p, f := proxyTestManager(t)
	if _, err := p.Apply(context.Background(), testRoutes()); err != nil {
		t.Fatal(err)
	}
	file := filepath.Join(p.policy.DataDir, "etc", caddyConfigName)
	first, _ := os.ReadFile(file)
	creates := f.count("create")
	// Same domains in another order.
	cfg := testRoutes()
	cfg.Domains[0], cfg.Domains[1] = cfg.Domains[1], cfg.Domains[0]
	data, err := p.Apply(context.Background(), cfg)
	if err != nil {
		t.Fatal(err)
	}
	second, _ := os.ReadFile(file)
	if string(first) != string(second) {
		t.Fatal("the same domains must give the same config")
	}
	if f.count("create") != creates || f.count("rm") != 0 || f.count("start") != 1 {
		t.Fatalf("a running proxy must not be recreated or restarted: %v", f.calls)
	}
	if data["reloaded"] != true || f.count("exec epicwing-proxy caddy reload --config /etc/epicwing-proxy/caddy.json") != 1 {
		t.Fatalf("changes go through a reload: %v", f.calls)
	}
}

func TestProxyRecreatedOnlyWhenPolicyChanges(t *testing.T) {
	p, f := proxyTestManager(t)
	if _, err := p.Apply(context.Background(), testRoutes()); err != nil {
		t.Fatal(err)
	}
	p.policy.ProxyImage = strings.Replace(testProxyImage, "4c6e", "5c6e", 1)
	data, err := p.Apply(context.Background(), testRoutes())
	if err != nil {
		t.Fatal(err)
	}
	if f.count("rm -f epicwing-proxy") != 1 || data["reloaded"] != false || !f.proxy.running {
		t.Fatalf("a new image recreates the proxy: %v %v", data, f.calls)
	}
}

func TestProxyStartsStoppedContainer(t *testing.T) {
	p, f := proxyTestManager(t)
	if _, err := p.Apply(context.Background(), testRoutes()); err != nil {
		t.Fatal(err)
	}
	f.proxy.running = false
	data, err := p.Apply(context.Background(), testRoutes())
	if err != nil || data["reloaded"] != false || !f.proxy.running {
		t.Fatalf("stopped proxy must be started: %v %v", data, err)
	}
}

func TestProxyApplyRejects(t *testing.T) {
	long := ProxyConfig{}
	for i := 0; i <= maxProxyDomains; i++ {
		long.Domains = append(long.Domains, ProxyRoute{Domain: "d" + itoa(i) + ".example.com", Server: "srv", Port: 80})
	}
	cases := map[string]ProxyConfig{
		"bad domain":    {Domains: []ProxyRoute{{Domain: "*.example.com", Server: "srv", Port: 80}}},
		"ip as domain":  {Domains: []ProxyRoute{{Domain: "10.0.0.1", Server: "srv", Port: 80}}},
		"twice":         {Domains: []ProxyRoute{{Domain: "a.example.com", Server: "s1", Port: 80}, {Domain: "a.example.com", Server: "s2", Port: 80}}},
		"bad server":    {Domains: []ProxyRoute{{Domain: "a.example.com", Server: "../x", Port: 80}}},
		"server option": {Domains: []ProxyRoute{{Domain: "a.example.com", Server: "-x", Port: 80}}},
		"port zero":     {Domains: []ProxyRoute{{Domain: "a.example.com", Server: "srv", Port: 0}}},
		"port too high": {Domains: []ProxyRoute{{Domain: "a.example.com", Server: "srv", Port: 70000}}},
		"too many":      long,
	}
	for name, cfg := range cases {
		t.Run(name, func(t *testing.T) {
			p, f := proxyTestManager(t)
			if _, err := p.Apply(context.Background(), cfg); err == nil {
				t.Fatal("expected an error")
			}
			if len(f.calls) != 0 {
				t.Fatalf("docker must not run: %v", f.calls)
			}
			if _, err := os.Stat(filepath.Join(p.policy.DataDir, "etc", caddyConfigName)); err == nil {
				t.Fatal("no config may be written")
			}
		})
	}
}

func TestProxyApplyNeedsWeb(t *testing.T) {
	p, f := proxyTestManager(t)
	p.policy = WebPolicy{}
	if _, err := p.Apply(context.Background(), testRoutes()); !errors.Is(err, errWebDisabled) {
		t.Fatalf("want errWebDisabled, got %v", err)
	}
	if len(f.calls) != 0 {
		t.Fatal("docker must not run")
	}
}

func TestProxyRefusesForeignContainer(t *testing.T) {
	p, f := proxyTestManager(t)
	f.proxy.exists = true
	f.proxy.labels = map[string]string{}
	if _, err := p.Apply(context.Background(), testRoutes()); err == nil {
		t.Fatal("a foreign container with the proxy name must not be used")
	}
	if f.count("rm") != 0 || f.count("start") != 0 {
		t.Fatalf("a foreign container must not be touched: %v", f.calls)
	}
}

func TestProxyStartPortInUse(t *testing.T) {
	p, f := proxyTestManager(t)
	f.startErr = errors.New("docker start: exit status 1: Bind for 203.0.113.10:80 failed: port is already allocated")
	_, err := p.Apply(context.Background(), testRoutes())
	if errorCode(err) != codePortInUse {
		t.Fatalf("want PORT_IN_USE, got %v", err)
	}
}

func TestProxyWatchRestartsOnlyAfterApply(t *testing.T) {
	p, f := proxyTestManager(t)
	p.watchOnce(context.Background())
	if len(f.calls) != 0 {
		t.Fatal("no proxy before the first apply")
	}
	if _, err := p.Apply(context.Background(), testRoutes()); err != nil {
		t.Fatal(err)
	}
	f.proxy.running = false
	p.watchOnce(context.Background())
	if !f.proxy.running {
		t.Fatal("watch must start a stopped proxy")
	}
}

func TestCaddyConfig(t *testing.T) {
	w := testWebPolicy("/x")
	cfg := testRoutes()
	if err := validateProxyConfig(&cfg); err != nil {
		t.Fatal(err)
	}
	raw, err := buildCaddyConfig(w, cfg.Domains)
	if err != nil {
		t.Fatal(err)
	}
	var c struct {
		Admin struct{ Listen string }
		Apps  struct {
			HTTP struct {
				HTTPPort  int `json:"http_port"`
				HTTPSPort int `json:"https_port"`
				Servers   map[string]struct {
					Listen []string
					Routes []struct {
						Match  []struct{ Host []string }
						Handle []struct {
							Handler   string
							Upstreams []struct{ Dial string }
						}
					}
				}
			}
			TLS struct {
				Automation struct {
					Policies []struct {
						Subjects []string
						Issuers  []struct{ Module, CA, Email string }
						OnDemand bool `json:"on_demand"`
					}
					OnDemand any `json:"on_demand"`
				}
			} `json:"tls"`
		}
	}
	if err := json.Unmarshal(raw, &c); err != nil {
		t.Fatal(err)
	}
	if c.Admin.Listen != "localhost:2019" || c.Apps.HTTP.HTTPPort != 8080 || c.Apps.HTTP.HTTPSPort != 8443 {
		t.Fatalf("admin or ports wrong: %+v", c)
	}
	srv := c.Apps.HTTP.Servers["epicwing"]
	if len(srv.Listen) != 1 || srv.Listen[0] != ":8443" || len(srv.Routes) != 2 {
		t.Fatalf("server wrong: %+v", srv)
	}
	r := srv.Routes[0]
	if r.Match[0].Host[0] != "blog.example.com" || r.Handle[0].Handler != "reverse_proxy" || r.Handle[0].Upstreams[0].Dial != "srv-a:80" {
		t.Fatalf("route wrong: %+v", r)
	}
	pol := c.Apps.TLS.Automation.Policies
	if len(pol) != 1 || strings.Join(pol[0].Subjects, ",") != "blog.example.com,shop.example.com" {
		t.Fatalf("certificates only for the listed domains: %+v", pol)
	}
	if pol[0].OnDemand || c.Apps.TLS.Automation.OnDemand != nil {
		t.Fatal("on-demand TLS must stay off")
	}
	if is := pol[0].Issuers[0]; is.Module != "acme" || is.CA != acmeStaging || is.Email != "ops@example.com" {
		t.Fatalf("issuer wrong: %+v", is)
	}

	empty, err := buildCaddyConfig(w, nil)
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(empty), `"tls"`) || !strings.Contains(string(empty), `"servers": {}`) {
		t.Fatalf("no domains, no server and no certificates: %s", empty)
	}
}

func TestProxyConnectToleratesRaces(t *testing.T) {
	p, f := proxyTestManager(t)
	f.addNetwork("ew-web-gone", "10.213.0.0/29", map[string]string{webLabel: "true"})
	if _, err := p.Apply(context.Background(), testRoutes()); err != nil {
		t.Fatal(err)
	}
	f.addNetwork("ew-web-new", "10.213.0.8/29", map[string]string{webLabel: "true"})
	f.connectErr = errors.New("network ew-web-new not found")
	if _, err := p.Apply(context.Background(), testRoutes()); err != nil {
		t.Fatalf("a network removed meanwhile must not fail the apply: %v", err)
	}
	f.connectErr = errors.New("permission denied")
	if _, err := p.Apply(context.Background(), testRoutes()); err == nil {
		t.Fatal("other connect errors must be reported")
	}
}
