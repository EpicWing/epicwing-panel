//go:build !windows

package main

import (
	"context"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/coder/websocket"
)

// An old panel that answers 502 must not keep the agent on its connection: every
// attempt has to dial again, so a changed DNS name is picked up.
func TestFailedAttemptsDialAgain(t *testing.T) {
	var opened atomic.Int32
	srv := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		http.Error(w, "bad gateway", http.StatusBadGateway)
	}))
	srv.Config.ConnState = func(_ net.Conn, state http.ConnState) {
		if state == http.StateNew {
			opened.Add(1)
		}
	}
	srv.Start()
	defer srv.Close()

	for range 3 {
		if err := session(context.Background(), strings.Replace(srv.URL, "http", "ws", 1), "node", nil, nil); err == nil {
			t.Fatal("a 502 must not count as a connection")
		}
	}
	if got := opened.Load(); got != 3 {
		t.Fatalf("3 attempts used %d connections, want 3", got)
	}
}

func TestPanelClientStillUpgrades(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		c, err := websocket.Accept(w, r, nil)
		if err == nil {
			c.Close(websocket.StatusNormalClosure, "")
		}
	}))
	defer srv.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	c, _, err := websocket.Dial(ctx, srv.URL, &websocket.DialOptions{HTTPClient: panelClient})
	if err != nil {
		t.Fatal(err)
	}
	c.CloseNow()
}
