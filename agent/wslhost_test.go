//go:build !windows

package main

import (
	"os"
	"path/filepath"
	"testing"
)

func TestCapToHost(t *testing.T) {
	cases := []struct{ total, used, hostFree, want int64 }{
		{1_000_000, 20_000, 50_000, 70_000}, // Windows drive has less room than the vhdx
		{100_000, 20_000, 500_000, 100_000}, // the Linux disk is the smaller one
		{100_000, 20_000, 0, 20_000},        // Windows drive is full
		{100_000, 20_000, -1, 100_000},      // no value
	}
	for _, c := range cases {
		if got := capToHost(c.total, c.used, c.hostFree); got != c.want {
			t.Errorf("capToHost(%d, %d, %d) = %d, want %d", c.total, c.used, c.hostFree, got, c.want)
		}
	}
}

func TestReadHostDisk(t *testing.T) {
	dir := t.TempDir()
	file := filepath.Join(dir, "host-disk")
	for content, want := range map[string]string{
		"/mnt/c\n":     "/mnt/c",
		"/mnt/d":       "/mnt/d",
		"/etc":         "",
		"/mnt/c/../..": "",
		"":             "",
	} {
		if err := os.WriteFile(file, []byte(content), 0o600); err != nil {
			t.Fatal(err)
		}
		if got := readHostDisk(file); got != want {
			t.Errorf("readHostDisk(%q) = %q, want %q", content, got, want)
		}
	}
	if got := readHostDisk(filepath.Join(dir, "missing")); got != "" {
		t.Errorf("missing file gave %q", got)
	}
}
