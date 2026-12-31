//go:build !windows

package main

import (
	"net"
	"net/netip"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

const testProxyImage = "caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0"

// The same image with another digest.
var otherProxyImage = "caddy:2.11.9-alpine@sha256:" + strings.Repeat("1", 64)

func testWebPolicy(dir string) WebPolicy {
	return WebPolicy{
		Enabled:    true,
		BindIP:     "203.0.113.10",
		HTTPPort:   8080,
		HTTPSPort:  8443,
		Subnet:     netip.MustParsePrefix("10.213.0.0/16"),
		ProxyImage: testProxyImage,
		ProxyCaps:  []string{"NET_BIND_SERVICE"},
		ACMEEmail:  "ops@example.com",
		ACMECA:     "staging",
		DataDir:    dir,
	}
}

// hostAddress returns a non-loopback IPv4 address of this machine, the web section
// needs one for bind_ip.
func hostAddress(t *testing.T) string {
	addrs, err := net.InterfaceAddrs()
	if err != nil {
		t.Skip(err)
	}
	for _, a := range addrs {
		if n, ok := a.(*net.IPNet); ok && n.IP.To4() != nil && !n.IP.IsLoopback() {
			return n.IP.String()
		}
	}
	t.Skip("no non-loopback IPv4 address on this host")
	return ""
}

func TestWebSectionIsOptional(t *testing.T) {
	file := filepath.Join(t.TempDir(), "policy.json")
	os.WriteFile(file, []byte(`{"allowed_images":["nginx:1.27"],"port_min":25000,"port_max":25100}`), 0o600)
	p := loadPolicyFile(file)
	if p.Web.Enabled || len(p.AllowedImages) != 1 || p.PortMax != 25100 {
		t.Fatalf("a policy without web must load as before: %+v", p)
	}
	os.WriteFile(file, []byte(`{"allowed_images":["nginx:1.27"],"port_min":25000,"port_max":25100,"web":{"enabled":false}}`), 0o600)
	if p := loadPolicyFile(file); p.Web.Enabled {
		t.Fatal("enabled:false must keep web off")
	}
}

func TestWebSectionDefaults(t *testing.T) {
	ip := hostAddress(t)
	w, err := parseWebPolicy(&webPolicyFile{Enabled: true, ProxyImage: testProxyImage}, ip)
	if err != nil {
		t.Fatal(err)
	}
	if w.BindIP != ip || w.HTTPPort != 8080 || w.HTTPSPort != 8443 ||
		w.Subnet.String() != "10.213.0.0/16" || w.ACMECA != "production" ||
		w.DataDir != "/var/lib/epicwing/proxy" || strings.Join(w.ProxyCaps, ",") != "NET_BIND_SERVICE" {
		t.Fatalf("unexpected defaults: %+v", w)
	}
	if w.acmeDirectory() != acmeProduction {
		t.Fatal("production must use the production directory")
	}
	none := []string{}
	w, err = parseWebPolicy(&webPolicyFile{Enabled: true, ProxyImage: testProxyImage, ProxyCaps: &none, ACMECA: "staging"}, ip)
	if err != nil || len(w.ProxyCaps) != 0 || w.acmeDirectory() != acmeStaging {
		t.Fatalf("explicit empty caps and staging: %+v %v", w, err)
	}
}

func TestWebSectionRejects(t *testing.T) {
	ip := hostAddress(t)
	caps := []string{"SYS_ADMIN"}
	cases := map[string]webPolicyFile{
		"no bind ip":        {ProxyImage: testProxyImage},
		"loopback":          {BindIP: "127.0.0.1", ProxyImage: testProxyImage},
		"foreign address":   {BindIP: "192.0.2.77", ProxyImage: testProxyImage},
		"low port":          {BindIP: ip, HTTPPort: 80, ProxyImage: testProxyImage},
		"same ports":        {BindIP: ip, HTTPPort: 9000, HTTPSPort: 9000, ProxyImage: testProxyImage},
		"public subnet":     {BindIP: ip, Subnet: "8.8.0.0/16", ProxyImage: testProxyImage},
		"subnet too big":    {BindIP: ip, Subnet: "10.0.0.0/8", ProxyImage: testProxyImage},
		"subnet too small":  {BindIP: ip, Subnet: "10.213.0.0/29", ProxyImage: testProxyImage},
		"subnet not masked": {BindIP: ip, Subnet: "10.213.0.1/16", ProxyImage: testProxyImage},
		"ipv6 subnet":       {BindIP: ip, Subnet: "fd00::/64", ProxyImage: testProxyImage},
		"image no digest":   {BindIP: ip, ProxyImage: "caddy:2.11.9-alpine"},
		"image bad digest":  {BindIP: ip, ProxyImage: "caddy@sha256:abc"},
		"bad cap":           {BindIP: ip, ProxyImage: testProxyImage, ProxyCaps: &caps},
		"bad email":         {BindIP: ip, ProxyImage: testProxyImage, ACMEEmail: "x\"@y"},
		"bad ca":            {BindIP: ip, ProxyImage: testProxyImage, ACMECA: "https://evil.example/acme"},
		"bad data dir":      {BindIP: ip, ProxyImage: testProxyImage, DataDir: "proxy"},
	}
	for name, f := range cases {
		t.Run(name, func(t *testing.T) {
			f.Enabled = true
			if _, err := parseWebPolicy(&f, ""); err == nil {
				t.Fatal("expected an error")
			}
		})
	}
}

func TestBrokenWebSectionKeepsGameServers(t *testing.T) {
	file := filepath.Join(t.TempDir(), "policy.json")
	os.WriteFile(file, []byte(`{"allowed_images":["nginx:1.27"],"port_min":25000,"port_max":25100,
		"web":{"enabled":true,"bind_ip":"127.0.0.1","proxy_image":"caddy:latest"}}`), 0o600)
	p := loadPolicyFile(file)
	if p.Web.Enabled {
		t.Fatal("a broken web section must turn web off")
	}
	if len(p.AllowedImages) != 1 || p.PortMin != 25000 {
		t.Fatalf("game servers must keep working: %+v", p)
	}
}

func TestValidDomain(t *testing.T) {
	good := []string{"example.com", "a.b.example.de", "xn--mnchen-3ya.de", "spike.epicl-hosting.de", "1a.example.io"}
	bad := []string{"", "localhost", "Example.com", "*.example.com", "example.com.", "-a.example.com",
		"a-.example.com", "a..example.com", "1.2.3.4", "ex ample.com", "exa_mple.com",
		strings.Repeat("a", 64) + ".com", strings.Repeat("a.", 127) + "com"}
	for _, d := range good {
		if !validDomain(d) {
			t.Errorf("%q should be valid", d)
		}
	}
	for _, d := range bad {
		if validDomain(d) {
			t.Errorf("%q should be invalid", d)
		}
	}
}
