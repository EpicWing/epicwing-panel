//go:build !windows

package main

import (
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/json"
	"encoding/pem"
	"math/big"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// writeTestCert stores a self-signed certificate where Caddy keeps its certificates.
func writeTestCert(t *testing.T, dataDir, issuerDir, domain string, notAfter time.Time) {
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	tmpl := &x509.Certificate{
		SerialNumber: big.NewInt(1),
		Subject:      pkix.Name{CommonName: domain},
		Issuer:       pkix.Name{CommonName: "Test CA"},
		DNSNames:     []string{domain},
		NotBefore:    notAfter.Add(-90 * 24 * time.Hour),
		NotAfter:     notAfter,
	}
	der, err := x509.CreateCertificate(rand.Reader, tmpl, tmpl, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	dir := filepath.Join(dataDir, "data", "caddy", "certificates", issuerDir, domain)
	if err := os.MkdirAll(dir, 0o750); err != nil {
		t.Fatal(err)
	}
	pemData := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der})
	if err := os.WriteFile(filepath.Join(dir, domain+".crt"), pemData, 0o600); err != nil {
		t.Fatal(err)
	}
}

func TestProxyStatus(t *testing.T) {
	p, _ := proxyTestManager(t)
	now := time.Date(2026, 12, 1, 12, 0, 0, 0, time.UTC)
	p.now = func() time.Time { return now }
	cfg := ProxyConfig{Domains: []ProxyRoute{
		{Domain: "ok.example.com", Server: "srv-a", Port: 80},
		{Domain: "old.example.com", Server: "srv-b", Port: 80},
		{Domain: "new.example.com", Server: "srv-c", Port: 80},
	}}
	if _, err := p.Apply(context.Background(), cfg); err != nil {
		t.Fatal(err)
	}
	dir := p.policy.DataDir
	writeTestCert(t, dir, "acme-staging-v02.api.letsencrypt.org-directory", "ok.example.com", now.Add(60*24*time.Hour))
	// An older certificate from another issuer must not win.
	writeTestCert(t, dir, "acme-v02.api.letsencrypt.org-directory", "ok.example.com", now.Add(5*24*time.Hour))
	writeTestCert(t, dir, "acme-v02.api.letsencrypt.org-directory", "old.example.com", now.Add(-time.Hour))
	// A certificate filed under a domain it does not cover is ignored.
	writeTestCert(t, dir, "acme-v02.api.letsencrypt.org-directory", "new.example.com", now.Add(time.Hour))
	os.Rename(
		filepath.Join(dir, "data/caddy/certificates/acme-v02.api.letsencrypt.org-directory/new.example.com/new.example.com.crt"),
		filepath.Join(dir, "data/caddy/certificates/acme-v02.api.letsencrypt.org-directory/new.example.com/tmp.crt"))
	logLines := strings.Join([]string{
		`{"level":"info","msg":"obtaining certificate","identifier":"new.example.com"}`,
		`not json`,
		`{"level":"error","logger":"tls.obtain","msg":"could not get certificate from issuer","identifier":"new.example.com","error":"HTTP 403 urn:ietf:params:acme:error:unauthorized: Invalid response"}`,
		`{"level":"error","msg":"will retry","identifiers":["ok.example.com"],"error":"old failure"}`,
	}, "\n")
	os.WriteFile(filepath.Join(dir, "data", "logs", "caddy.log"), []byte(logLines), 0o600)

	data, err := p.Status(context.Background(), 0)
	if err != nil {
		t.Fatal(err)
	}
	if data["enabled"] != true || data["running"] != true || data["current"] != true || data["total"] != 3 || data["next"] != -1 {
		t.Fatalf("unexpected status %v", data)
	}
	got := map[string]map[string]any{}
	for _, e := range data["domains"].([]any) {
		m := e.(map[string]any)
		got[m["domain"].(string)] = m
	}
	ok := got["ok.example.com"]
	if ok["state"] != "active" || ok["staging"] != true || ok["not_after"] != now.Add(60*24*time.Hour).Format(time.RFC3339) || ok["error"] != nil {
		t.Fatalf("ok domain: %v", ok)
	}
	if got["old.example.com"]["state"] != "expired" {
		t.Fatalf("old domain: %v", got["old.example.com"])
	}
	n := got["new.example.com"]
	if n["state"] != "pending" || !strings.Contains(n["error"].(string), "unauthorized") {
		t.Fatalf("new domain: %v", n)
	}
}

func TestProxyStatusPagesStayBelowFrameLimit(t *testing.T) {
	p, _ := proxyTestManager(t)
	cfg := ProxyConfig{}
	long := strings.Repeat("a", 63) + "." + strings.Repeat("b", 63) + "." + strings.Repeat("c", 63) + "."
	var logs []string
	for i := 0; i < 45; i++ {
		d := long + "x" + itoa(i) + ".com"
		cfg.Domains = append(cfg.Domains, ProxyRoute{Domain: d, Server: strings.Repeat("f", 36), Port: 8080})
		logs = append(logs, `{"level":"error","identifier":"`+d+`","msg":"`+strings.Repeat("e", 300)+`"}`)
	}
	if _, err := p.Apply(context.Background(), cfg); err != nil {
		t.Fatal(err)
	}
	os.WriteFile(filepath.Join(p.policy.DataDir, "data", "logs", "caddy.log"), []byte(strings.Join(logs, "\n")), 0o600)
	offset, pages := 0, 0
	for offset != -1 {
		data, err := p.Status(context.Background(), offset)
		if err != nil {
			t.Fatal(err)
		}
		frame, _ := json.Marshal(resultFrame("0123456789abcdef", data, nil))
		if len(frame) > 16*1024 {
			t.Fatalf("page at %d is %d bytes, over the panel limit", offset, len(frame))
		}
		offset = data["next"].(int)
		pages++
	}
	if pages != 3 {
		t.Fatalf("45 domains in pages of %d: got %d pages", statusPageSize, pages)
	}
	if _, err := p.Status(context.Background(), -1); err == nil {
		t.Fatal("negative offset must be rejected")
	}
}

func TestProxyStatusWithoutWebOrApply(t *testing.T) {
	p, f := proxyTestManager(t)
	data, err := p.Status(context.Background(), 0)
	if err != nil || data["total"] != 0 || data["running"] != false {
		t.Fatalf("before any apply: %v %v", data, err)
	}
	p.policy = WebPolicy{}
	f.calls = nil
	data, err = p.Status(context.Background(), 0)
	if err != nil || data["enabled"] != false || len(f.calls) != 0 {
		t.Fatalf("web off: %v %v", data, err)
	}
}
