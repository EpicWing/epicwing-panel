package main

import (
	"errors"
	"fmt"
	"net"
	"net/netip"
	"path/filepath"
	"regexp"
	"strings"
)

const (
	defaultWebHTTPPort  = 8080
	defaultWebHTTPSPort = 8443
	defaultWebSubnet    = "10.213.0.0/16"
	defaultWebDataDir   = "/var/lib/epicwing/proxy"
	webNetworkBits      = 29
	acmeProduction      = "https://acme-v02.api.letsencrypt.org/directory"
	acmeStaging         = "https://acme-staging-v02.api.letsencrypt.org/directory"
)

var (
	// proxyImageRe accepts name[:tag]@sha256:<digest>. The digest is required, so the
	// proxy never runs an image that changed under the same tag.
	proxyImageRe = regexp.MustCompile(`^[a-z0-9]+(?:[._/-][a-z0-9]+)*(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?@sha256:[0-9a-f]{64}$`)
	acmeEmailRe  = regexp.MustCompile(`^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$`)
	// proxyAllowedCaps is everything the proxy may get. The official Caddy image needs
	// NET_BIND_SERVICE only because its binary carries that file capability.
	proxyAllowedCaps = map[string]bool{"NET_BIND_SERVICE": true}
)

// webPolicyFile is the optional "web" section of policy.json.
type webPolicyFile struct {
	Enabled    bool      `json:"enabled"`
	BindIP     string    `json:"bind_ip"`
	HTTPPort   int       `json:"http_port"`
	HTTPSPort  int       `json:"https_port"`
	Subnet     string    `json:"subnet"`
	ProxyImage string    `json:"proxy_image"`
	ProxyCaps  *[]string `json:"proxy_caps"`
	ACMEEmail  string    `json:"acme_email"`
	ACMECA     string    `json:"acme_ca"`
	DataDir    string    `json:"data_dir"`
}

// WebPolicy is the checked web hosting setup of a node. The zero value means web
// hosting is off.
type WebPolicy struct {
	Enabled bool
	// BindIP is the host address for ports 80 and 443.
	BindIP string
	// HTTPPort and HTTPSPort are the ports the proxy listens on inside its container.
	HTTPPort  int
	HTTPSPort int
	// Subnet is the range the internal /29 networks of web servers come from.
	Subnet     netip.Prefix
	ProxyImage string
	ProxyCaps  []string
	ACMEEmail  string
	// ACMECA is "production" or "staging".
	ACMECA  string
	DataDir string
}

// acmeDirectory returns the ACME directory URL of the configured CA.
func (w WebPolicy) acmeDirectory() string {
	if w.ACMECA == "staging" {
		return acmeStaging
	}
	return acmeProduction
}

// parseWebPolicy checks the web section. nil means the section is missing, which keeps
// web hosting off. fallbackBindIP is the bind_ip of the policy itself.
func parseWebPolicy(f *webPolicyFile, fallbackBindIP string) (WebPolicy, error) {
	if f == nil || !f.Enabled {
		return WebPolicy{}, nil
	}
	w := WebPolicy{
		Enabled:    true,
		BindIP:     f.BindIP,
		HTTPPort:   f.HTTPPort,
		HTTPSPort:  f.HTTPSPort,
		ProxyImage: f.ProxyImage,
		ACMEEmail:  f.ACMEEmail,
		ACMECA:     f.ACMECA,
		DataDir:    f.DataDir,
	}
	if w.BindIP == "" {
		w.BindIP = fallbackBindIP
	}
	if w.BindIP == "" {
		return WebPolicy{}, errors.New("web needs a bind_ip (in the web section or in the policy)")
	}
	if !validBindIP(w.BindIP) {
		return WebPolicy{}, fmt.Errorf("web bind_ip %q is not an address of this host", w.BindIP)
	}
	if net.ParseIP(w.BindIP).IsLoopback() {
		return WebPolicy{}, errors.New("web bind_ip must be a public address, not loopback")
	}
	if w.HTTPPort == 0 {
		w.HTTPPort = defaultWebHTTPPort
	}
	if w.HTTPSPort == 0 {
		w.HTTPSPort = defaultWebHTTPSPort
	}
	for _, p := range []int{w.HTTPPort, w.HTTPSPort} {
		if p < 1024 || p > 65535 {
			return WebPolicy{}, fmt.Errorf("web port %d must be between 1024 and 65535", p)
		}
	}
	if w.HTTPPort == w.HTTPSPort {
		return WebPolicy{}, errors.New("web http_port and https_port must differ")
	}
	subnet, err := parseWebSubnet(f.Subnet)
	if err != nil {
		return WebPolicy{}, err
	}
	w.Subnet = subnet
	if !proxyImageRe.MatchString(w.ProxyImage) {
		return WebPolicy{}, errors.New("web proxy_image must be name:tag@sha256:<digest>")
	}
	if f.ProxyCaps == nil {
		w.ProxyCaps = []string{"NET_BIND_SERVICE"}
	} else {
		for _, c := range *f.ProxyCaps {
			if !proxyAllowedCaps[c] {
				return WebPolicy{}, fmt.Errorf("web proxy_caps may not contain %q", c)
			}
		}
		w.ProxyCaps = append([]string{}, *f.ProxyCaps...)
	}
	if w.ACMEEmail != "" && (len(w.ACMEEmail) > 254 || !acmeEmailRe.MatchString(w.ACMEEmail)) {
		return WebPolicy{}, errors.New("web acme_email is not a valid address")
	}
	switch w.ACMECA {
	case "":
		w.ACMECA = "production"
	case "production", "staging":
	default:
		return WebPolicy{}, errors.New(`web acme_ca must be "production" or "staging"`)
	}
	if w.DataDir == "" {
		w.DataDir = defaultWebDataDir
	}
	if !validDataDir(w.DataDir) {
		return WebPolicy{}, errors.New("web data_dir is not a clean absolute path")
	}
	return w, nil
}

// parseWebSubnet accepts a private IPv4 range between /16 and /28. Empty means the default.
func parseWebSubnet(s string) (netip.Prefix, error) {
	if s == "" {
		s = defaultWebSubnet
	}
	p, err := netip.ParsePrefix(s)
	if err != nil || !p.Addr().Is4() || p.Masked() != p {
		return netip.Prefix{}, fmt.Errorf("web subnet %q is not an IPv4 network address", s)
	}
	if !p.Addr().IsPrivate() || p.Bits() < 16 || p.Bits() > webNetworkBits-1 {
		return netip.Prefix{}, fmt.Errorf("web subnet %q must be a private range between /16 and /28", s)
	}
	return p, nil
}

// proxyDir returns a directory below the proxy data dir.
func (w WebPolicy) proxyDir(name string) string {
	return filepath.Join(w.DataDir, name)
}

// validDomain accepts a lowercase host name with at least two labels, as the panel
// stores it (IDN already in punycode). IP addresses and wildcards are rejected.
func validDomain(d string) bool {
	if len(d) < 3 || len(d) > 253 {
		return false
	}
	labels := strings.Split(d, ".")
	if len(labels) < 2 {
		return false
	}
	for _, l := range labels {
		if len(l) == 0 || len(l) > 63 || l[0] == '-' || l[len(l)-1] == '-' {
			return false
		}
		for _, c := range l {
			if !(c >= 'a' && c <= 'z' || c >= '0' && c <= '9' || c == '-') {
				return false
			}
		}
	}
	tld := labels[len(labels)-1]
	return strings.IndexFunc(tld, func(c rune) bool { return c < '0' || c > '9' }) >= 0
}
