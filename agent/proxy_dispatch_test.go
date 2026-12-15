//go:build !windows

package main

import (
	"context"
	"encoding/json"
	"testing"
)

func TestDispatchProxyActions(t *testing.T) {
	p, f := proxyTestManager(t)
	d := &commandDispatcher{proxy: p}
	ctx := context.Background()

	data, err := d.execute(ctx, "proxy.status", nil)
	if err != nil || data["enabled"] != true {
		t.Fatalf("status without params: %v %v", data, err)
	}
	if _, err := d.execute(ctx, "proxy.status", json.RawMessage(`{"offset":0,"all":true}`)); err == nil {
		t.Fatal("unknown status parameter must be rejected")
	}
	if _, err := d.execute(ctx, "proxy.apply", json.RawMessage(`{"domains":[],"on_demand":true}`)); err == nil {
		t.Fatal("unknown apply parameter must be rejected")
	}
	if _, err := d.execute(ctx, "proxy.apply", nil); err == nil {
		t.Fatal("apply without params must be rejected")
	}
	if _, err := d.execute(ctx, "proxy.restart", json.RawMessage(`{}`)); err == nil {
		t.Fatal("unknown proxy action must be rejected")
	}
	if len(f.calls) != 1 {
		t.Fatalf("only the status inspect may reach docker: %v", f.calls)
	}
	data, err = d.execute(ctx, "proxy.apply", json.RawMessage(`{"domains":[{"domain":"a.example.com","server":"srv-a","port":80}]}`))
	if err != nil || data["domains"] != 1 {
		t.Fatalf("apply: %v %v", data, err)
	}
}
