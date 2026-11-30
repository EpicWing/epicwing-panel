package main

import (
	"context"
	"errors"
	"fmt"
	"net/netip"
	"strings"
)

const (
	// webLabel marks the internal network of a web server.
	webLabel = "epicwing.web"
	// webServerLabel names the server a web network belongs to.
	webServerLabel   = "epicwing.web.server"
	webNetworkPrefix = "ew-web-"
)

var errNoWebSubnet = errors.New("no free /29 network left in the web subnet")

// webNetworkName returns the internal network of a web server.
func webNetworkName(server string) string {
	return webNetworkPrefix + server
}

// nextWebSubnet returns the first /29 inside base that overlaps none of the used ranges.
func nextWebSubnet(base netip.Prefix, used []netip.Prefix) (netip.Prefix, error) {
	size := uint32(1) << (32 - webNetworkBits)
	start := base.Masked().Addr().As4()
	first := uint32(start[0])<<24 | uint32(start[1])<<16 | uint32(start[2])<<8 | uint32(start[3])
	count := uint32(1) << (webNetworkBits - base.Bits())
	for i := uint32(0); i < count; i++ {
		v := first + i*size
		addr := netip.AddrFrom4([4]byte{byte(v >> 24), byte(v >> 16), byte(v >> 8), byte(v)})
		candidate := netip.PrefixFrom(addr, webNetworkBits)
		free := true
		for _, u := range used {
			if u.Overlaps(candidate) {
				free = false
				break
			}
		}
		if free {
			return candidate, nil
		}
	}
	return netip.Prefix{}, errNoWebSubnet
}

// usedWebSubnets lists the IPv4 ranges of all Docker networks on this host, so a new
// web network never collides with any of them.
func (m *containerManager) usedWebSubnets(ctx context.Context) ([]netip.Prefix, error) {
	ids, err := m.run(ctx, "network", "ls", "-q")
	if err != nil {
		return nil, err
	}
	fields := strings.Fields(ids)
	if len(fields) == 0 {
		return nil, nil
	}
	args := append([]string{"network", "inspect", "--format", "{{range .IPAM.Config}}{{.Subnet}} {{end}}"}, fields...)
	out, err := m.run(ctx, args...)
	if err != nil {
		return nil, err
	}
	var used []netip.Prefix
	for _, s := range strings.Fields(out) {
		if p, err := netip.ParsePrefix(s); err == nil && p.Addr().Is4() {
			used = append(used, p)
		}
	}
	return used, nil
}

// webNetworkLabel returns the epicwing.web label of a network, or ok=false if the
// network does not exist.
func (m *containerManager) webNetworkLabel(ctx context.Context, name string) (string, bool) {
	out, err := m.run(ctx, "network", "inspect", "--format", `{{index .Labels "`+webLabel+`"}}`, name)
	if err != nil {
		return "", false
	}
	return out, true
}

// ensureWebNetwork creates the internal network of a web server. created is true when
// this call made it, so a failed create can remove it again.
func (m *containerManager) ensureWebNetwork(ctx context.Context, server string) (name string, created bool, err error) {
	name = webNetworkName(server)
	if label, ok := m.webNetworkLabel(ctx, name); ok {
		if label != "true" {
			return "", false, fmt.Errorf("network %s exists and is not a web network", name)
		}
		return name, false, nil
	}
	used, err := m.usedWebSubnets(ctx)
	if err != nil {
		return "", false, fmt.Errorf("listing docker networks: %w", err)
	}
	subnet, err := nextWebSubnet(m.policy.Web.Subnet, used)
	if err != nil {
		return "", false, err
	}
	// --internal: no route out, only the web server and the proxy are in it.
	// ICC stays on (the default) so the proxy can reach the server.
	if _, err := m.run(ctx, "network", "create", "--internal",
		"--label", webLabel+"=true", "--label", webServerLabel+"="+server,
		"--subnet", subnet.String(), name); err != nil {
		return "", false, fmt.Errorf("creating network %s: %w", name, err)
	}
	return name, true, nil
}

// removeWebNetwork removes the internal network of a server, if there is one. The
// proxy is disconnected first, docker refuses to remove a network in use.
func (m *containerManager) removeWebNetwork(ctx context.Context, server string) error {
	name := webNetworkName(server)
	label, ok := m.webNetworkLabel(ctx, name)
	if !ok || label != "true" {
		return nil
	}
	_, _ = m.run(ctx, "network", "disconnect", "--force", name, proxyContainerName)
	if _, err := m.run(ctx, "network", "rm", name); err != nil {
		return fmt.Errorf("removing network %s: %w", name, err)
	}
	return nil
}

// connectProxy attaches the proxy to a web network. A missing proxy is fine: it joins
// all web networks when it is created. A container with the proxy's name but without
// its label is never connected.
func (m *containerManager) connectProxy(ctx context.Context, network string) error {
	out, err := m.run(ctx, "inspect", "--format", `{{index .Config.Labels "`+proxyLabel+`"}}`, proxyContainerName)
	if err != nil {
		return nil
	}
	if out != "true" {
		return fmt.Errorf("container %s exists but is not the epicwing proxy", proxyContainerName)
	}
	_, err = m.run(ctx, "network", "connect", network, proxyContainerName)
	if err != nil && strings.Contains(strings.ToLower(err.Error()), "already exists") {
		return nil
	}
	return err
}
