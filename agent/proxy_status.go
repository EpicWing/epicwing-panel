package main

import (
	"bytes"
	"context"
	"crypto/x509"
	"encoding/json"
	"encoding/pem"
	"errors"
	"io"
	"os"
	"path/filepath"
	"strings"
	"time"
)

const (
	// statusPageSize keeps a proxy.status result below the panel's 16 KiB frame limit.
	statusPageSize  = 20
	statusErrorLen  = 200
	statusLogWindow = 256 << 10
	maxCertFileSize = 64 << 10
)

// certInfo is the newest certificate found for a domain.
type certInfo struct {
	notAfter time.Time
	issuer   string
	staging  bool
}

// findCert looks through Caddy's storage (certificates/<issuer>/<domain>/<domain>.crt)
// and returns the certificate valid for the domain that expires last.
func findCert(root, domain string) (certInfo, bool) {
	issuers, err := os.ReadDir(root)
	if err != nil {
		return certInfo{}, false
	}
	var best certInfo
	found := false
	for _, iss := range issuers {
		if !iss.IsDir() {
			continue
		}
		path := filepath.Join(root, iss.Name(), domain, domain+".crt")
		cert, err := readLeafCert(path)
		if err != nil || cert.VerifyHostname(domain) != nil {
			continue
		}
		if !found || cert.NotAfter.After(best.notAfter) {
			best = certInfo{
				notAfter: cert.NotAfter,
				issuer:   cert.Issuer.CommonName,
				staging:  strings.Contains(iss.Name(), "staging"),
			}
			found = true
		}
	}
	return best, found
}

func readLeafCert(path string) (*x509.Certificate, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	data, err := io.ReadAll(io.LimitReader(f, maxCertFileSize))
	if err != nil {
		return nil, err
	}
	block, _ := pem.Decode(data)
	if block == nil || block.Type != "CERTIFICATE" {
		return nil, errors.New("no certificate in file")
	}
	return x509.ParseCertificate(block.Bytes)
}

// lastCertErrors reads the end of the Caddy log and returns the newest certificate
// error per domain.
func lastCertErrors(logFile string) map[string]string {
	errs := map[string]string{}
	f, err := os.Open(logFile)
	if err != nil {
		return errs
	}
	defer f.Close()
	if info, err := f.Stat(); err == nil && info.Size() > statusLogWindow {
		if _, err := f.Seek(info.Size()-statusLogWindow, io.SeekStart); err != nil {
			return errs
		}
	}
	data, err := io.ReadAll(io.LimitReader(f, statusLogWindow))
	if err != nil {
		return errs
	}
	for _, line := range bytes.Split(data, []byte("\n")) {
		var e struct {
			Level       string   `json:"level"`
			Msg         string   `json:"msg"`
			Error       string   `json:"error"`
			Identifier  string   `json:"identifier"`
			Identifiers []string `json:"identifiers"`
		}
		if json.Unmarshal(line, &e) != nil || e.Level != "error" {
			continue
		}
		text := e.Msg
		if e.Error != "" {
			text += ": " + e.Error
		}
		if len(text) > statusErrorLen {
			text = strings.ToValidUTF8(text[:statusErrorLen], "")
		}
		ids := e.Identifiers
		if e.Identifier != "" {
			ids = append(ids, e.Identifier)
		}
		for _, id := range ids {
			errs[strings.ToLower(id)] = text
		}
	}
	return errs
}

// Status reports the proxy container and, page by page, the certificate of every
// applied domain: state is "active", "expired" or "pending" (no certificate yet).
func (p *proxyManager) Status(ctx context.Context, offset int) (map[string]any, error) {
	if !p.policy.Enabled {
		return map[string]any{"enabled": false}, nil
	}
	if offset < 0 {
		return nil, errors.New("offset must not be negative")
	}
	var cfg ProxyConfig
	data, err := os.ReadFile(filepath.Join(p.policy.proxyDir("etc"), desiredStateName))
	if err == nil {
		if err := json.Unmarshal(data, &cfg); err != nil {
			return nil, errors.New("the stored proxy state is unreadable")
		}
	} else if !errors.Is(err, os.ErrNotExist) {
		return nil, err
	}
	st, err := p.inspect(ctx)
	if err != nil {
		return nil, err
	}

	total := len(cfg.Domains)
	end := min(offset+statusPageSize, total)
	page := []any{}
	if offset < total {
		certRoot := filepath.Join(p.policy.proxyDir("data"), "caddy", "certificates")
		logErrs := lastCertErrors(filepath.Join(p.policy.proxyDir("data"), "logs", "caddy.log"))
		now := p.now()
		for _, r := range cfg.Domains[offset:end] {
			entry := map[string]any{"domain": r.Domain, "server": r.Server, "state": "pending"}
			if c, ok := findCert(certRoot, r.Domain); ok {
				entry["not_after"] = c.notAfter.UTC().Format(time.RFC3339)
				entry["issuer"] = c.issuer
				entry["staging"] = c.staging
				entry["state"] = "active"
				if !now.Before(c.notAfter) {
					entry["state"] = "expired"
				}
			}
			if msg, ok := logErrs[r.Domain]; ok && entry["state"] != "active" {
				entry["error"] = msg
			}
			page = append(page, entry)
		}
	}
	return map[string]any{
		"enabled": true,
		"running": st.running,
		"current": st.exists && st.managed && st.spec == specHash(p.createArgs()),
		"acme_ca": p.policy.ACMECA,
		"total":   total,
		"offset":  offset,
		"domains": page,
		"next":    nextOffset(end, total),
		"image":   p.policy.ProxyImage,
	}, nil
}

// nextOffset returns the offset of the next page, or -1 when there is none.
func nextOffset(end, total int) int {
	if end >= total {
		return -1
	}
	return end
}
