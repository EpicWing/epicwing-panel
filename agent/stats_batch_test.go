package main

import "testing"

func TestParseInspectStats(t *testing.T) {
	out := "/srv1|true|running|2026-12-20T03:00:12.38Z|4242\n" +
		"/srv2|true|exited|2026-12-19T10:00:00Z|0\n" +
		"/other|false|running|2026-12-20T03:00:12Z|99\n" +
		"broken line\n"
	got := parseInspectStats(out)
	if len(got) != 2 {
		t.Fatalf("got %d containers, want 2: %+v", len(got), got)
	}
	if s := got["srv1"]; s.status != "running" || s.pid != 4242 || s.startedAt != "2026-12-20T03:00:12.38Z" {
		t.Fatalf("srv1 = %+v", s)
	}
	if s := got["srv2"]; s.status != "exited" || s.pid != 0 {
		t.Fatalf("srv2 = %+v", s)
	}
	if _, ok := got["other"]; ok {
		t.Fatal("container without the managed label must be skipped")
	}
}

func TestParseUsageStats(t *testing.T) {
	out := "srv1|12.50%|512MiB / 2GiB|1.5kB / 3MB\n" +
		"srv2|--|0B / 0B|0B / 0B\n" +
		"srv3|0.00%|1GiB / 4GiB|0B / 0B\n"
	got := parseUsageStats(out)
	if len(got) != 2 {
		t.Fatalf("got %d lines, want 2 (srv2 has no cpu value): %+v", len(got), got)
	}
	u := got["srv1"]
	if u.cpu != 12.5 || u.memoryUsed != 512<<20 || u.memoryLimit != 2<<30 || u.networkRx != 1500 || u.networkTx != 3000000 {
		t.Fatalf("srv1 = %+v", u)
	}
	if got["srv3"].memoryLimit != 4<<30 {
		t.Fatalf("srv3 = %+v", got["srv3"])
	}
}
