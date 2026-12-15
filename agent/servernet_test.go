//go:build !windows

package main

import (
	"context"
	"errors"
	"strings"
	"testing"
)

func netRunner(inspectFails, createFails bool) (dockerRunner, *[]string) {
	var seen []string
	return func(ctx context.Context, args ...string) (string, error) {
		seen = append(seen, strings.Join(args, " "))
		if args[1] == "inspect" && inspectFails {
			return "", errors.New("no such network")
		}
		if args[1] == "create" && createFails {
			return "", errors.New("boom")
		}
		return "", nil
	}, &seen
}

func TestEnsureServerNetworkCreatesIsolatedNetwork(t *testing.T) {
	serverNetwork.Store("")
	run, seen := netRunner(true, false)
	if err := ensureServerNetwork(context.Background(), run); err != nil {
		t.Fatal(err)
	}
	joined := strings.Join(*seen, "\n")
	for _, want := range []string{"network create", "--ipv6", "enable_icc=false", serverNetworkName} {
		if !strings.Contains(joined, want) {
			t.Errorf("missing %q in %q", want, joined)
		}
	}
	if currentServerNetwork() != serverNetworkName {
		t.Error("network not marked ready")
	}
	serverNetwork.Store("")
}

func TestEnsureServerNetworkKeepsExisting(t *testing.T) {
	serverNetwork.Store("")
	run, seen := netRunner(false, false)
	if err := ensureServerNetwork(context.Background(), run); err != nil {
		t.Fatal(err)
	}
	if len(*seen) != 1 {
		t.Errorf("expected only an inspect call, got %v", *seen)
	}
	serverNetwork.Store("")
}

func TestEnsureServerNetworkFailureLeavesDefaultNetwork(t *testing.T) {
	serverNetwork.Store("")
	run, _ := netRunner(true, true)
	if err := ensureServerNetwork(context.Background(), run); err == nil {
		t.Fatal("expected an error")
	}
	if currentServerNetwork() != "" {
		t.Error("network must not be used after a failure")
	}
}

func TestContainersJoinServerNetwork(t *testing.T) {
	m, calls := containerTestManager("true")
	m.network = serverNetworkName
	if _, err := m.Create(context.Background(), containerTestSpec()); err != nil {
		t.Fatal(err)
	}
	if got := strings.Join(createCall(calls), " "); !strings.Contains(got, "--network "+serverNetworkName) {
		t.Errorf("create without network: %q", got)
	}
	im, _, _ := dataTestManager()
	im.network = serverNetworkName
	args := strings.Join(im.installArgs(InstallSpec{
		Name: "srv-1", Image: "nginx:1.27", InstallerImage: "nginx:1.27",
		InstallerEntrypoint: "bash", InstallScript: "exit 0",
	}), " ")
	if !strings.Contains(args, "--network "+serverNetworkName) {
		t.Errorf("install without network: %q", args)
	}
}

func TestNothingRunsWithoutServerNetwork(t *testing.T) {
	m, calls := containerTestManager("true")
	m.network = ""
	if _, err := m.Create(context.Background(), containerTestSpec()); errorCode(err) != codeNetworkMissing {
		t.Fatalf("create: want NETWORK_MISSING, got %v", err)
	}
	if len(*calls) != 0 {
		t.Fatalf("docker create must not run without the server network: %v", *calls)
	}
	if err := m.Start(context.Background(), "web-1"); errorCode(err) != codeNetworkMissing {
		t.Fatalf("start: want NETWORK_MISSING, got %v", err)
	}
	for _, c := range *calls {
		if c[0] == "start" {
			t.Fatal("docker start must not run without the server network")
		}
	}
	im, icalls, _ := dataTestManager()
	im.network = ""
	_, err := im.Install(context.Background(), InstallSpec{
		Name: "srv-1", Image: "nginx:1.27", InstallerImage: "nginx:1.27",
		InstallerEntrypoint: "bash", InstallScript: "exit 0",
	})
	if errorCode(err) != codeNetworkMissing || len(*icalls) != 0 {
		t.Fatalf("install: want NETWORK_MISSING without docker calls, got %v %v", err, *icalls)
	}
}

func TestServerNetworkIsCreatedOnDemand(t *testing.T) {
	m, calls := containerTestManager("true")
	m.network = ""
	tries := 0
	m.ensureNet = func(context.Context) (string, error) {
		tries++
		if tries == 1 {
			return "", errors.New("docker not ready")
		}
		return serverNetworkName, nil
	}
	if _, err := m.Create(context.Background(), containerTestSpec()); errorCode(err) != codeNetworkMissing {
		t.Fatalf("first try: want NETWORK_MISSING, got %v", err)
	}
	if _, err := m.Create(context.Background(), containerTestSpec()); err != nil {
		t.Fatalf("second try: %v", err)
	}
	if got := strings.Join(createCall(calls), " "); !strings.Contains(got, "--network "+serverNetworkName) {
		t.Errorf("create without network: %q", got)
	}
}
