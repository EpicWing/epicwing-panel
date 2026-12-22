//go:build !windows

package main

import (
	"context"
	"testing"
	"time"
)

// A pull for one server must not hold up the commands of the others.
func TestPullDoesNotHoldTheCommandLock(t *testing.T) {
	m, _ := containerTestManager("true")
	inner := m.run
	pulling, release := make(chan struct{}), make(chan struct{})
	m.run = func(ctx context.Context, args ...string) (string, error) {
		if args[0] == "image" {
			return "", errNotManaged // not on the node yet
		}
		return inner(ctx, args...)
	}
	m.pull = func(context.Context, ...string) (string, error) {
		close(pulling)
		<-release
		return "", context.Canceled
	}
	d := &commandDispatcher{containers: m, slots: make(chan struct{}, maxOpenCommands)}
	done := make(chan error, 1)
	go func() { done <- d.pullFirst(context.Background(), rawJSON(dispatchCreateParams)) }()
	<-pulling
	if !d.mu.TryLock() {
		t.Fatal("the pull holds the command lock")
	}
	d.mu.Unlock()
	close(release)
	if <-done == nil {
		t.Fatal("a failed pull must be reported")
	}
}

func TestInstallsWaitForTheirTurnWithoutTheLock(t *testing.T) {
	m, _ := containerTestManager("true")
	d := &commandDispatcher{containers: m, slots: make(chan struct{}, maxOpenCommands), installs: make(chan struct{}, 1)}
	d.mu.Lock() // another command is running
	defer d.mu.Unlock()
	finished := make(chan map[string]any, 1)
	frame := panelFrame{ID: "1", Action: "container.install", Params: rawJSON(`{"name":"web-1"}`)}
	go func() { finished <- d.runInstall(context.Background(), frame) }()
	select {
	case f := <-finished:
		if f["ok"] != false {
			t.Fatalf("an empty install spec must fail, got %v", f)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("the install waits for the command lock")
	}

	d.installs <- struct{}{} // the only place is taken
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if f := d.runInstall(ctx, frame); f["ok"] != false {
		t.Fatalf("a cancelled wait must fail, got %v", f)
	}
}
