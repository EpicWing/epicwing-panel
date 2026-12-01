package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"sync"
	"time"
)

// The proxy's container and network names. They are variables only so the Docker
// integration test can run next to a real proxy under its own names.
var (
	proxyContainerName = "epicwing-proxy"
	proxyNetworkName   = "epicwing-proxy"
)

const (
	// proxyLabel marks the proxy container and its network. It is deliberately not
	// managedLabel, so the proxy never shows up as a server.
	proxyLabel = "epicwing.proxy"
	// proxySpecLabel holds a hash of the create arguments. A different hash means the
	// policy changed (image, address, ports) and the container must be created again.
	proxySpecLabel = "epicwing.proxy.spec"

	proxyConfigDir   = "/etc/epicwing-proxy"
	proxyConfigFile  = proxyConfigDir + "/caddy.json"
	caddyConfigName  = "caddy.json"
	desiredStateName = "desired.json"
	maxProxyDomains  = 2000
	proxyWatchEvery  = time.Minute
)

// ProxyRoute sends HTTPS traffic for one domain to a port of a web server.
type ProxyRoute struct {
	Domain string `json:"domain"`
	Server string `json:"server"`
	Port   int    `json:"port"`
}

// ProxyConfig is the complete set of domains of this node. Every proxy.apply replaces
// the previous one.
type ProxyConfig struct {
	Domains []ProxyRoute `json:"domains"`
}

// proxyManager runs the node's reverse proxy (Caddy) and keeps its configuration.
type proxyManager struct {
	mu       sync.Mutex
	policy   WebPolicy
	run      dockerRunner
	uid, gid int
	mkdir    func(path string, perm os.FileMode) error
	now      func() time.Time
	// lastWatchErr avoids logging the same watch failure every minute.
	lastWatchErr string
}

func newProxyManager(policy WebPolicy) *proxyManager {
	return &proxyManager{
		policy: policy,
		run:    runDocker,
		mkdir:  os.MkdirAll,
		uid:    os.Getuid(),
		gid:    os.Getgid(),
		now:    time.Now,
	}
}

var errWebDisabled = errors.New("web hosting is not enabled on this node")

// validateProxyConfig checks every route and sorts them by domain, so the same set
// always gives the same Caddy configuration.
func validateProxyConfig(cfg *ProxyConfig) error {
	if len(cfg.Domains) > maxProxyDomains {
		return fmt.Errorf("at most %d domains per node", maxProxyDomains)
	}
	seen := make(map[string]bool, len(cfg.Domains))
	for _, r := range cfg.Domains {
		if !validDomain(r.Domain) {
			return fmt.Errorf("invalid domain %q", r.Domain)
		}
		if seen[r.Domain] {
			return fmt.Errorf("domain %q is listed twice", r.Domain)
		}
		seen[r.Domain] = true
		if !containerNameRe.MatchString(r.Server) {
			return fmt.Errorf("invalid server name for %s", r.Domain)
		}
		if r.Port < 1 || r.Port > 65535 {
			return fmt.Errorf("invalid port %d for %s", r.Port, r.Domain)
		}
	}
	sort.Slice(cfg.Domains, func(i, j int) bool { return cfg.Domains[i].Domain < cfg.Domains[j].Domain })
	return nil
}

// Apply writes the complete desired state and loads it into Caddy. Calling it again
// with the same domains changes nothing.
func (p *proxyManager) Apply(ctx context.Context, cfg ProxyConfig) (map[string]any, error) {
	if !p.policy.Enabled {
		return nil, errWebDisabled
	}
	if cfg.Domains == nil {
		cfg.Domains = []ProxyRoute{}
	}
	if err := validateProxyConfig(&cfg); err != nil {
		return nil, err
	}
	caddy, err := buildCaddyConfig(p.policy, cfg.Domains)
	if err != nil {
		return nil, err
	}
	desired, err := json.Marshal(cfg)
	if err != nil {
		return nil, err
	}

	p.mu.Lock()
	defer p.mu.Unlock()
	if err := p.prepareDirs(); err != nil {
		return nil, err
	}
	etc := p.policy.proxyDir("etc")
	if err := writeFileAtomic(filepath.Join(etc, caddyConfigName), caddy); err != nil {
		return nil, fmt.Errorf("writing the proxy config: %w", err)
	}
	if err := writeFileAtomic(filepath.Join(etc, desiredStateName), desired); err != nil {
		return nil, fmt.Errorf("writing the proxy state: %w", err)
	}
	started, err := p.ensure(ctx)
	if err != nil {
		return nil, err
	}
	// A freshly started proxy reads the file itself. A running one gets the new
	// config through its admin API, which never drops open connections.
	if !started {
		if err := p.reload(ctx); err != nil {
			return nil, err
		}
	}
	return map[string]any{"domains": len(cfg.Domains), "reloaded": !started}, nil
}

// reload loads the config file into the running Caddy via its admin API. Caddy skips
// the reload when the config did not change.
func (p *proxyManager) reload(ctx context.Context) error {
	if _, err := p.run(ctx, "exec", proxyContainerName, "caddy", "reload", "--config", proxyConfigFile); err != nil {
		return fmt.Errorf("reloading the proxy: %w", err)
	}
	return nil
}

func (p *proxyManager) prepareDirs() error {
	for _, d := range []string{"data", "data/logs", "config", "etc"} {
		if err := p.mkdir(p.policy.proxyDir(d), 0o750); err != nil {
			return fmt.Errorf("creating the proxy directory: %w", err)
		}
	}
	return nil
}

// createArgs returns the docker create arguments, including the spec hash label.
func (p *proxyManager) createArgs() []string {
	w := p.policy
	args := []string{
		"create", "--name", proxyContainerName,
		"--label", proxyLabel + "=true",
		"--network", proxyNetworkName,
		"--restart", "unless-stopped",
		"--user", fmt.Sprintf("%d:%d", p.uid, p.gid),
		"--cap-drop", "ALL",
	}
	for _, c := range w.ProxyCaps {
		args = append(args, "--cap-add", c)
	}
	args = append(args,
		"--security-opt", "no-new-privileges",
		"--pids-limit", "256",
		"--log-opt", "max-size=10m", "--log-opt", "max-file=3",
		"-p", fmt.Sprintf("%s:80:%d/tcp", w.BindIP, w.HTTPPort),
		"-p", fmt.Sprintf("%s:443:%d/tcp", w.BindIP, w.HTTPSPort),
		"-e", "XDG_DATA_HOME=/data", "-e", "XDG_CONFIG_HOME=/config",
		"--mount", "type=bind,src="+w.proxyDir("data")+",dst=/data",
		"--mount", "type=bind,src="+w.proxyDir("config")+",dst=/config",
		"--mount", "type=bind,src="+w.proxyDir("etc")+",dst="+proxyConfigDir+",readonly",
		w.ProxyImage,
		"caddy", "run", "--config", proxyConfigFile,
	)
	// The ACME account goes into the hash as well. Caddy keeps its certificate cache
	// across a reload, so a new CA only takes effect in a new container.
	hashed := append(append([]string{}, args...), "acme_ca="+w.acmeDirectory(), "acme_email="+w.ACMEEmail)
	sum := sha256.Sum256([]byte(strings.Join(hashed, "\x00")))
	hash := hex.EncodeToString(sum[:8])
	// The label goes in front of the image, everything after it is the command.
	return append(args[:3:3], append([]string{"--label", proxySpecLabel + "=" + hash}, args[3:]...)...)
}

func specHash(args []string) string {
	for i, a := range args {
		if a == "--label" && i+1 < len(args) && strings.HasPrefix(args[i+1], proxySpecLabel+"=") {
			return strings.TrimPrefix(args[i+1], proxySpecLabel+"=")
		}
	}
	return ""
}

// proxyState is what docker reports about the proxy container.
type proxyState struct {
	exists, managed, running bool
	spec                     string
}

func (p *proxyManager) inspect(ctx context.Context) (proxyState, error) {
	format := `{{index .Config.Labels "` + proxyLabel + `"}}|{{index .Config.Labels "` + proxySpecLabel + `"}}|{{.State.Running}}`
	out, err := p.run(ctx, "inspect", "--format", format, proxyContainerName)
	if err != nil {
		if noSuchRe.MatchString(err.Error()) {
			return proxyState{}, nil
		}
		return proxyState{}, err
	}
	parts := strings.Split(out, "|")
	if len(parts) != 3 {
		return proxyState{}, fmt.Errorf("unexpected inspect output %q", out)
	}
	return proxyState{exists: true, managed: parts[0] == "true", spec: parts[1], running: parts[2] == "true"}, nil
}

// ensure makes the proxy exist, match the policy, sit in every web network and run.
// started is true when the proxy was (re)started and so read its config file itself.
func (p *proxyManager) ensure(ctx context.Context) (started bool, err error) {
	args := p.createArgs()
	st, err := p.inspect(ctx)
	if err != nil {
		return false, err
	}
	if st.exists && !st.managed {
		return false, fmt.Errorf("a container named %s exists and is not the epicwing proxy", proxyContainerName)
	}
	if st.exists && st.spec != specHash(args) {
		// Only a policy change gets here (image, address, ports), never a domain change.
		log.Printf("proxy settings changed, creating the proxy container again")
		if _, err := p.run(ctx, "rm", "-f", proxyContainerName); err != nil {
			return false, fmt.Errorf("removing the old proxy: %w", err)
		}
		st = proxyState{}
	}
	if !st.exists {
		if err := p.ensureNetwork(ctx); err != nil {
			return false, err
		}
		if err := p.prepareDirs(); err != nil {
			return false, err
		}
		if _, err := p.run(ctx, args...); err != nil {
			return false, fmt.Errorf("creating the proxy: %w", err)
		}
	}
	if err := p.connectWebNetworks(ctx); err != nil {
		return false, err
	}
	if st.running {
		return false, nil
	}
	if _, err := p.run(ctx, "start", proxyContainerName); err != nil {
		return false, fmt.Errorf("starting the proxy: %w", classifyDockerError(err))
	}
	return true, nil
}

// ensureNetwork creates the proxy's own network for outgoing traffic (ACME) and its
// published ports. Only the proxy is in it.
func (p *proxyManager) ensureNetwork(ctx context.Context) error {
	out, err := p.run(ctx, "network", "inspect", "--format", `{{index .Labels "`+proxyLabel+`"}}`, proxyNetworkName)
	if err == nil {
		if out != "true" {
			return fmt.Errorf("network %s exists and is not the proxy network", proxyNetworkName)
		}
		return nil
	}
	if _, err := p.run(ctx, "network", "create", "--label", proxyLabel+"=true", proxyNetworkName); err != nil {
		return fmt.Errorf("creating network %s: %w", proxyNetworkName, err)
	}
	return nil
}

// connectWebNetworks attaches the proxy to every web network it is not in yet.
func (p *proxyManager) connectWebNetworks(ctx context.Context) error {
	out, err := p.run(ctx, "network", "ls", "--filter", "label="+webLabel+"=true", "--format", "{{.Name}}")
	if err != nil {
		return fmt.Errorf("listing web networks: %w", err)
	}
	wanted := strings.Fields(out)
	if len(wanted) == 0 {
		return nil
	}
	joined, err := p.run(ctx, "inspect", "--format", `{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}`, proxyContainerName)
	if err != nil {
		return err
	}
	have := map[string]bool{}
	for _, n := range strings.Fields(joined) {
		have[n] = true
	}
	for _, n := range wanted {
		if have[n] || !strings.HasPrefix(n, webNetworkPrefix) {
			continue
		}
		if _, err := p.run(ctx, "network", "connect", n, proxyContainerName); err != nil {
			// A create or remove of a web server may have won the race, both are fine.
			lower := strings.ToLower(err.Error())
			if strings.Contains(lower, "already exists") || strings.Contains(lower, "not found") {
				continue
			}
			return fmt.Errorf("connecting the proxy to %s: %w", n, err)
		}
	}
	return nil
}

// watch keeps the proxy running while the panel is connected. It only acts once a
// config was applied, so a node without domains gets no proxy.
func (p *proxyManager) watch(ctx context.Context) {
	if !p.policy.Enabled {
		return
	}
	t := time.NewTicker(proxyWatchEvery)
	defer t.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-t.C:
		}
		p.watchOnce(ctx)
	}
}

func (p *proxyManager) watchOnce(ctx context.Context) {
	if _, err := os.Stat(filepath.Join(p.policy.proxyDir("etc"), caddyConfigName)); err != nil {
		return
	}
	p.mu.Lock()
	started, err := p.ensure(ctx)
	p.mu.Unlock()
	msg := ""
	if err != nil {
		msg = err.Error()
	}
	if msg != "" && msg != p.lastWatchErr {
		log.Printf("proxy: %s", msg)
	}
	p.lastWatchErr = msg
	if started {
		log.Printf("proxy was not running, started it again")
	}
}

// writeFileAtomic writes via a temporary file and rename, so Caddy never reads a
// half written config.
func writeFileAtomic(path string, data []byte) error {
	tmp, err := os.CreateTemp(filepath.Dir(path), "."+filepath.Base(path)+".*")
	if err != nil {
		return err
	}
	name := tmp.Name()
	defer os.Remove(name)
	if _, err := tmp.Write(data); err != nil {
		tmp.Close()
		return err
	}
	if err := tmp.Chmod(0o640); err != nil {
		tmp.Close()
		return err
	}
	if err := tmp.Close(); err != nil {
		return err
	}
	return os.Rename(name, path)
}
