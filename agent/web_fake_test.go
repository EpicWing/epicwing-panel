//go:build !windows

package main

import (
	"context"
	"errors"
	"fmt"
	"sort"
	"strings"
)

// fakeWebDocker keeps just enough docker state (proxy container, networks) to test the
// proxy manager and web networks without a daemon.
type fakeWebDocker struct {
	calls    []string
	networks map[string]map[string]string // name -> labels
	subnets  map[string]string
	members  map[string][]string // network -> containers
	proxy    struct {
		exists, running bool
		labels          map[string]string
	}
	startErr   error
	connectErr error
	// createErr fails docker create of a server; onCreate runs just before that.
	createErr error
	onCreate  func()
}

func newFakeWebDocker() *fakeWebDocker {
	return &fakeWebDocker{
		networks: map[string]map[string]string{},
		subnets:  map[string]string{},
		members:  map[string][]string{},
	}
}

func labelsFrom(args []string) map[string]string {
	l := map[string]string{}
	for i, a := range args {
		if a == "--label" && i+1 < len(args) {
			k, v, _ := strings.Cut(args[i+1], "=")
			l[k] = v
		}
	}
	return l
}

func flagValue(args []string, flag string) string {
	for i, a := range args {
		if a == flag && i+1 < len(args) {
			return args[i+1]
		}
	}
	return ""
}

func (f *fakeWebDocker) addNetwork(name, subnet string, labels map[string]string) {
	f.networks[name] = labels
	f.subnets[name] = subnet
}

func (f *fakeWebDocker) proxyNetworks() []string {
	var out []string
	for n, list := range f.members {
		for _, c := range list {
			if c == proxyContainerName {
				out = append(out, n)
			}
		}
	}
	sort.Strings(out)
	return out
}

func (f *fakeWebDocker) count(prefix string) int {
	n := 0
	for _, c := range f.calls {
		if strings.HasPrefix(c, prefix) {
			n++
		}
	}
	return n
}

func (f *fakeWebDocker) run(_ context.Context, args ...string) (string, error) {
	f.calls = append(f.calls, strings.Join(args, " "))
	last := args[len(args)-1]
	switch args[0] {
	case "inspect":
		format := args[2]
		if last != proxyContainerName {
			// A server container: managed, and its own id.
			if strings.Contains(format, managedLabel) {
				return "true", nil
			}
			return "id-" + last, nil
		}
		if !f.proxy.exists {
			return "", errors.New("Error: No such object: " + last)
		}
		switch {
		case strings.Contains(format, "State.Running"):
			return fmt.Sprintf("%s|%s|%t", f.proxy.labels[proxyLabel], f.proxy.labels[proxySpecLabel], f.proxy.running), nil
		case strings.Contains(format, "NetworkSettings.Networks"):
			return strings.Join(f.proxyNetworks(), " "), nil
		default:
			return f.proxy.labels[proxyLabel], nil
		}
	case "create":
		if flagValue(args, "--name") == proxyContainerName {
			f.proxy.exists = true
			f.proxy.running = false
			f.proxy.labels = labelsFrom(args)
			n := flagValue(args, "--network")
			f.members[n] = append(f.members[n], proxyContainerName)
			return "proxyid", nil
		}
		if f.onCreate != nil {
			f.onCreate()
		}
		if f.createErr != nil {
			return "", f.createErr
		}
		name := flagValue(args, "--name")
		n := flagValue(args, "--network")
		f.members[n] = append(f.members[n], name)
		return "id-" + name, nil
	case "start":
		if f.startErr != nil {
			return "", f.startErr
		}
		f.proxy.running = true
		return "", nil
	case "rm":
		if last == proxyContainerName {
			f.proxy.exists = false
			f.proxy.running = false
		}
		for n, list := range f.members {
			f.members[n] = without(list, last)
		}
		return "", nil
	case "exec":
		return "", nil
	case "network":
		return f.network(args[1:])
	}
	return "", nil
}

func without(list []string, s string) []string {
	var out []string
	for _, x := range list {
		if x != s {
			out = append(out, x)
		}
	}
	return out
}

func (f *fakeWebDocker) network(args []string) (string, error) {
	last := args[len(args)-1]
	switch args[0] {
	case "inspect":
		format := args[2]
		if strings.Contains(format, "IPAM") {
			var out []string
			for _, id := range args[3:] {
				out = append(out, f.subnets[id])
			}
			return strings.Join(out, "\n"), nil
		}
		labels, ok := f.networks[last]
		if !ok {
			return "", errors.New("network " + last + " not found")
		}
		key := strings.TrimSuffix(strings.TrimPrefix(format, `{{index .Labels "`), `"}}`)
		return labels[key], nil
	case "create":
		f.addNetwork(last, flagValue(args, "--subnet"), labelsFrom(args))
		return "netid", nil
	case "ls":
		var names []string
		for n, labels := range f.networks {
			if flagValue(args, "--filter") == "label="+webLabel+"=true" && labels[webLabel] != "true" {
				continue
			}
			names = append(names, n)
		}
		sort.Strings(names)
		return strings.Join(names, "\n"), nil
	case "connect":
		if f.connectErr != nil {
			return "", f.connectErr
		}
		for _, c := range f.members[args[1]] {
			if c == args[2] {
				return "", errors.New("endpoint with name " + c + " already exists in network " + args[1])
			}
		}
		f.members[args[1]] = append(f.members[args[1]], args[2])
		return "", nil
	case "disconnect":
		f.members[args[2]] = without(f.members[args[2]], last)
		return "", nil
	case "rm":
		// Like docker: a network with containers in it cannot be removed.
		if len(f.members[last]) > 0 {
			return "", errors.New("error while removing network: network " + last + " has active endpoints")
		}
		delete(f.networks, last)
		delete(f.subnets, last)
		delete(f.members, last)
		return "", nil
	}
	return "", nil
}
