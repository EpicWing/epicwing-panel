package main

import (
	"encoding/json"
	"fmt"
	"strconv"
)

const (
	// Paths inside the proxy container.
	caddyStorageRoot = "/data/caddy"
	caddyLogFile     = "/data/logs/caddy.log"
)

// buildCaddyConfig returns the Caddy JSON config for the given routes. Certificates
// are only managed for these domains (no on-demand TLS). Caddy's automatic HTTPS adds
// the HTTP to HTTPS redirect and answers the HTTP-01 challenge on the HTTP port.
func buildCaddyConfig(w WebPolicy, routes []ProxyRoute) ([]byte, error) {
	servers := map[string]any{}
	apps := map[string]any{}
	if len(routes) > 0 {
		subjects := make([]string, 0, len(routes))
		caddyRoutes := make([]any, 0, len(routes))
		for _, r := range routes {
			subjects = append(subjects, r.Domain)
			caddyRoutes = append(caddyRoutes, map[string]any{
				"match": []any{map[string]any{"host": []string{r.Domain}}},
				"handle": []any{map[string]any{
					"handler":   "reverse_proxy",
					"upstreams": []any{map[string]any{"dial": r.Server + ":" + strconv.Itoa(r.Port)}},
				}},
				"terminal": true,
			})
		}
		servers["epicwing"] = map[string]any{
			"listen": []string{":" + strconv.Itoa(w.HTTPSPort)},
			"routes": caddyRoutes,
			// Only HTTP/1.1 and HTTP/2 over TCP. The node publishes 443/tcp only, so
			// HTTP/3 (UDP) would only make browsers try and fall back.
			"protocols": []string{"h1", "h2"},
		}
		issuer := map[string]any{"module": "acme", "ca": w.acmeDirectory()}
		if w.ACMEEmail != "" {
			issuer["email"] = w.ACMEEmail
		}
		apps["tls"] = map[string]any{
			"automation": map[string]any{
				"policies": []any{map[string]any{"subjects": subjects, "issuers": []any{issuer}}},
			},
		}
	}
	apps["http"] = map[string]any{
		"http_port":  w.HTTPPort,
		"https_port": w.HTTPSPort,
		"servers":    servers,
	}
	cfg := map[string]any{
		// The admin API only listens inside the proxy container.
		"admin": map[string]any{"listen": "localhost:2019"},
		"logging": map[string]any{"logs": map[string]any{"default": map[string]any{
			"level":   "INFO",
			"encoder": map[string]any{"format": "json"},
			"writer": map[string]any{
				"output": "file", "filename": caddyLogFile,
				"roll_size_mb": 5, "roll_keep": 2,
			},
		}}},
		"storage": map[string]any{"module": "file_system", "root": caddyStorageRoot},
		"apps":    apps,
	}
	out, err := json.MarshalIndent(cfg, "", "  ")
	if err != nil {
		return nil, fmt.Errorf("building the proxy config: %w", err)
	}
	return append(out, '\n'), nil
}
