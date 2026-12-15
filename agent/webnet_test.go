//go:build !windows

package main

import (
	"context"
	"errors"
	"net/netip"
	"strings"
	"testing"
)

func TestNextWebSubnet(t *testing.T) {
	base := netip.MustParsePrefix("10.213.0.0/16")
	p, err := nextWebSubnet(base, nil)
	if err != nil || p.String() != "10.213.0.0/29" {
		t.Fatalf("first: %v %v", p, err)
	}
	used := []netip.Prefix{netip.MustParsePrefix("10.213.0.0/29"), netip.MustParsePrefix("10.213.0.8/29")}
	if p, _ := nextWebSubnet(base, used); p.String() != "10.213.0.16/29" {
		t.Fatalf("skip used: %v", p)
	}
	// A bigger foreign network inside the range is skipped as a whole.
	used = []netip.Prefix{netip.MustParsePrefix("10.213.0.0/24")}
	if p, _ := nextWebSubnet(base, used); p.String() != "10.213.1.0/29" {
		t.Fatalf("skip overlap: %v", p)
	}
	small := netip.MustParsePrefix("10.213.0.0/28")
	used = []netip.Prefix{netip.MustParsePrefix("10.213.0.0/29"), netip.MustParsePrefix("10.213.0.8/29")}
	if _, err := nextWebSubnet(small, used); !errors.Is(err, errNoWebSubnet) {
		t.Fatalf("full range: %v", err)
	}
	// A range covering the whole web subnet blocks everything.
	used = []netip.Prefix{netip.MustParsePrefix("10.0.0.0/8")}
	if _, err := nextWebSubnet(base, used); !errors.Is(err, errNoWebSubnet) {
		t.Fatalf("covered range: %v", err)
	}
}

func webTestManager(t *testing.T, f *fakeWebDocker) *containerManager {
	m := &containerManager{
		policy: ContainerPolicy{
			AllowedImages: []string{"nginx:1.27"},
			PortMin:       25000,
			PortMax:       25100,
			Web:           testWebPolicy(t.TempDir()),
		},
		run:     f.run,
		network: serverNetworkName,
	}
	return m
}

func webSpec() ContainerSpec {
	return ContainerSpec{Name: "srv-web", Image: "nginx:1.27", Web: true, Env: map[string]string{"SERVER_PORT": "8080"}}
}

func TestCreateWebServer(t *testing.T) {
	f := newFakeWebDocker()
	f.addNetwork(serverNetworkName, "172.18.0.0/16", nil)
	f.addNetwork("bridge", "172.17.0.0/16", nil)
	f.addNetwork("ew-web-other", "10.213.0.0/29", map[string]string{webLabel: "true"})
	f.proxy.exists = true
	f.proxy.labels = map[string]string{proxyLabel: "true"}
	m := webTestManager(t, f)

	if _, err := m.Create(context.Background(), webSpec()); err != nil {
		t.Fatal(err)
	}
	net := webNetworkName("srv-web")
	labels, ok := f.networks[net]
	if !ok || labels[webLabel] != "true" || labels[webServerLabel] != "srv-web" {
		t.Fatalf("web network missing or unlabelled: %v", labels)
	}
	if f.subnets[net] != "10.213.0.8/29" {
		t.Fatalf("subnet must skip the used one: %s", f.subnets[net])
	}
	all := strings.Join(f.calls, "\n")
	if !strings.Contains(all, "network create --internal") {
		t.Errorf("web network must be internal: %s", all)
	}
	for _, c := range f.calls {
		if strings.HasPrefix(c, "create ") {
			if strings.Contains(c, " -p ") {
				t.Errorf("web server must not publish ports: %s", c)
			}
			if !strings.Contains(c, "--network "+serverNetworkName) {
				t.Errorf("web server must stay in the server network: %s", c)
			}
		}
	}
	members := strings.Join(f.members[net], ",")
	if members != "srv-web,"+proxyContainerName {
		t.Fatalf("web network members: %s", members)
	}
}

func TestCreateWebServerWithoutProxy(t *testing.T) {
	f := newFakeWebDocker()
	m := webTestManager(t, f)
	if _, err := m.Create(context.Background(), webSpec()); err != nil {
		t.Fatal(err)
	}
	if got := strings.Join(f.members[webNetworkName("srv-web")], ","); got != "srv-web" {
		t.Fatalf("only the server joins while there is no proxy: %s", got)
	}
}

func TestCreateWebServerRejects(t *testing.T) {
	f := newFakeWebDocker()
	m := webTestManager(t, f)
	spec := webSpec()
	spec.Ports = []PortMapping{{Host: 25001, Container: 8080, Proto: "tcp"}}
	if _, err := m.Create(context.Background(), spec); err == nil {
		t.Fatal("a web server with ports must be rejected")
	}
	m.policy.Web = WebPolicy{}
	if _, err := m.Create(context.Background(), webSpec()); err == nil {
		t.Fatal("web needs web hosting enabled")
	}
	if len(f.calls) != 0 {
		t.Fatalf("docker must not run for a rejected spec: %v", f.calls)
	}
	m.policy.Web = testWebPolicy(t.TempDir())
	f.addNetwork(webNetworkName("srv-web"), "10.1.0.0/29", map[string]string{"something": "else"})
	if _, err := m.Create(context.Background(), webSpec()); err == nil {
		t.Fatal("a foreign network with the same name must not be used")
	}
}

func TestCreateWebServerCleansUpAfterFailure(t *testing.T) {
	f := newFakeWebDocker()
	f.connectErr = errors.New("boom")
	m := webTestManager(t, f)
	if _, err := m.Create(context.Background(), webSpec()); err == nil {
		t.Fatal("expected an error")
	}
	if _, ok := f.networks[webNetworkName("srv-web")]; ok {
		t.Fatal("the new network must be removed again")
	}
	if f.count("rm -f srv-web") != 1 {
		t.Fatalf("the half created container must be removed: %v", f.calls)
	}
}

func TestRemoveWebServerDropsNetwork(t *testing.T) {
	f := newFakeWebDocker()
	f.proxy.exists = true
	f.proxy.labels = map[string]string{proxyLabel: "true"}
	m := webTestManager(t, f)
	if _, err := m.Create(context.Background(), webSpec()); err != nil {
		t.Fatal(err)
	}
	if err := m.Remove(context.Background(), "srv-web"); err != nil {
		t.Fatal(err)
	}
	if _, ok := f.networks[webNetworkName("srv-web")]; ok {
		t.Fatal("web network must be removed")
	}
	if f.count("network disconnect --force "+webNetworkName("srv-web")+" "+proxyContainerName) != 1 {
		t.Fatalf("proxy must be disconnected first: %v", f.calls)
	}
}

func TestRemoveGameServerLeavesNetworksAlone(t *testing.T) {
	f := newFakeWebDocker()
	f.addNetwork(webNetworkName("game-1"), "10.9.0.0/29", map[string]string{"other": "x"})
	m := webTestManager(t, f)
	if err := m.Remove(context.Background(), "game-1"); err != nil {
		t.Fatal(err)
	}
	if f.count("network rm") != 0 || f.count("network disconnect") != 0 {
		t.Fatalf("no network change for a server without web network: %v", f.calls)
	}
}
