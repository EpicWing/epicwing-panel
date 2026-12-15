//go:build !windows

package main

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"testing"
)

// Fixes from the 0.4.0 live test on a real node.

func imageTestManager(present bool, pullErr error) (*containerManager, *[]string, *[]string) {
	calls, pulls := &[]string{}, &[]string{}
	m := newContainerManager(ContainerPolicy{
		AllowedImages: []string{"ghcr.io/ptero-eggs/yolks:python_3.12"},
		ImageDigests: map[string]string{
			"ghcr.io/ptero-eggs/yolks:python_3.12": "sha256:196fee6764133099f82971c8e2fced2f0075c94930e90860c43f5e6619a7d575",
		},
		PortMin: 25000,
		PortMax: 25100,
	})
	m.network = serverNetworkName
	m.ensureNet = nil
	m.run = func(_ context.Context, args ...string) (string, error) {
		*calls = append(*calls, strings.Join(args, " "))
		if args[0] == "image" && !present {
			return "", errors.New("Error: No such image")
		}
		return "abc123", nil
	}
	m.pull = func(_ context.Context, args ...string) (string, error) {
		*pulls = append(*pulls, strings.Join(args, " "))
		*calls = append(*calls, strings.Join(args, " "))
		return "", pullErr
	}
	return m, calls, pulls
}

func pythonSpec() ContainerSpec {
	return ContainerSpec{Name: "srv-1", Image: "ghcr.io/ptero-eggs/yolks:python_3.12"}
}

const pinnedPython = "ghcr.io/ptero-eggs/yolks@sha256:196fee6764133099f82971c8e2fced2f0075c94930e90860c43f5e6619a7d575"

func TestMissingImageIsPulledBeforeCreate(t *testing.T) {
	m, calls, pulls := imageTestManager(false, nil)
	if _, err := m.Create(context.Background(), pythonSpec()); err != nil {
		t.Fatal(err)
	}
	if len(*pulls) != 1 || *pulls != nil && (*pulls)[0] != "pull --quiet "+pinnedPython {
		t.Fatalf("the image must be pulled once by digest with the long runner: %v", *pulls)
	}
	var order []string
	for _, c := range *calls {
		order = append(order, strings.Fields(c)[0])
	}
	if got := strings.Join(order, ","); got != "image,pull,create" {
		t.Fatalf("expected check, pull, create: %s", got)
	}
}

func TestPresentImageIsNotPulled(t *testing.T) {
	m, calls, pulls := imageTestManager(true, nil)
	if _, err := m.Create(context.Background(), pythonSpec()); err != nil {
		t.Fatal(err)
	}
	if len(*pulls) != 0 || (*calls)[0] != "image inspect --format {{.Id}} "+pinnedPython {
		t.Fatalf("no pull for a present image: %v", *calls)
	}
}

func TestFailedPullCreatesNothing(t *testing.T) {
	m, calls, _ := imageTestManager(false, errors.New("toomanyrequests"))
	_, err := m.Create(context.Background(), pythonSpec())
	if err == nil || !strings.Contains(err.Error(), "pulling image") {
		t.Fatalf("expected a pull error: %v", err)
	}
	for _, c := range *calls {
		if strings.HasPrefix(c, "create") {
			t.Fatalf("docker create must not run after a failed pull: %v", *calls)
		}
	}
}

func TestDefaultPullUsesLongTimeout(t *testing.T) {
	if pullTimeout <= dockerTimeout {
		t.Fatalf("pull timeout %s must be longer than %s", pullTimeout, dockerTimeout)
	}
	if newContainerManager(ContainerPolicy{}).pull == nil {
		t.Fatal("the production manager needs its own pull runner")
	}
}

// The proxy watch loop joins every web network. When docker create of the server
// fails after that, the rollback has to disconnect the proxy before it can remove
// the network.
func TestCreateWebRollbackWithProxyInNetwork(t *testing.T) {
	f := newFakeWebDocker()
	f.proxy.exists = true
	f.proxy.labels = map[string]string{proxyLabel: "true"}
	net := webNetworkName("srv-web")
	f.onCreate = func() { f.members[net] = append(f.members[net], proxyContainerName) }
	f.createErr = errors.New("docker create: signal: killed")
	m := webTestManager(t, f)
	if _, err := m.Create(context.Background(), webSpec()); err == nil {
		t.Fatal("expected the create error")
	}
	if _, ok := f.networks[net]; ok {
		t.Fatalf("the network must be gone after the rollback: %v", f.calls)
	}
	if f.count("network disconnect --force "+net+" "+proxyContainerName) != 1 {
		t.Fatalf("the proxy must be disconnected first: %v", f.calls)
	}
}

func TestCaddyConfigHasNoHTTP3(t *testing.T) {
	data, err := buildCaddyConfig(testWebPolicy(t.TempDir()), testRoutes().Domains)
	if err != nil {
		t.Fatal(err)
	}
	var cfg struct {
		Apps struct {
			HTTP struct {
				Servers map[string]struct {
					Protocols []string `json:"protocols"`
				} `json:"servers"`
			} `json:"http"`
		} `json:"apps"`
	}
	if err := json.Unmarshal(data, &cfg); err != nil {
		t.Fatal(err)
	}
	server, ok := cfg.Apps.HTTP.Servers["epicwing"]
	if !ok || strings.Join(server.Protocols, ",") != "h1,h2" {
		t.Fatalf("only h1 and h2 are allowed: %+v", cfg.Apps.HTTP.Servers)
	}
	if strings.Contains(string(data), "h3") {
		t.Fatal("the config must not mention h3")
	}
}

func TestACMEChangeRecreatesProxy(t *testing.T) {
	ctx := context.Background()
	for name, change := range map[string]func(w *WebPolicy){
		"ca":    func(w *WebPolicy) { w.ACMECA = "production" },
		"email": func(w *WebPolicy) { w.ACMEEmail = "other@example.com" },
	} {
		t.Run(name, func(t *testing.T) {
			p, f := proxyTestManager(t)
			if _, err := p.Apply(ctx, testRoutes()); err != nil {
				t.Fatal(err)
			}
			before := specHash(p.createArgs())
			change(&p.policy)
			if specHash(p.createArgs()) == before {
				t.Fatal("the spec hash must change")
			}
			data, err := p.Apply(ctx, testRoutes())
			if err != nil {
				t.Fatal(err)
			}
			if f.count("rm -f "+proxyContainerName) != 1 || data["reloaded"] != false || !f.proxy.running {
				t.Fatalf("a new ACME setting must recreate the proxy: %v %v", data, f.calls)
			}
		})
	}
}

func TestDomainChangeKeepsProxy(t *testing.T) {
	ctx := context.Background()
	p, f := proxyTestManager(t)
	if _, err := p.Apply(ctx, testRoutes()); err != nil {
		t.Fatal(err)
	}
	more := testRoutes()
	more.Domains = append(more.Domains, ProxyRoute{Domain: "new.example.com", Server: "srv-c", Port: 80})
	data, err := p.Apply(ctx, more)
	if err != nil {
		t.Fatal(err)
	}
	if f.count("rm -f "+proxyContainerName) != 0 || data["reloaded"] != true {
		t.Fatalf("a domain change only reloads: %v %v", data, f.calls)
	}
}
