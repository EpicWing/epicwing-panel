//go:build windows

package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// These tests run on a real Windows machine (GitHub Actions, windows-2025).

func winEngine(t *testing.T) (*procEngine, *containerManager) {
	t.Helper()
	base := t.TempDir()
	runtimes := os.Getenv("EPICWING_TEST_RUNTIMES")
	if runtimes == "" {
		runtimes = filepath.Join(base, "runtimes")
	}
	e, err := newProcEngine(filepath.Join(base, "servers"), filepath.Join(base, "state"), runtimes)
	if err != nil {
		t.Fatal(err)
	}
	old := engine
	engine = e
	t.Cleanup(func() {
		e.mu.Lock()
		var names []string
		for n := range e.servers {
			names = append(names, n)
		}
		e.mu.Unlock()
		for _, n := range names {
			_ = e.stop(n, 0, true)
		}
		engine = old
	})
	m := newContainerManager(ContainerPolicy{
		AllowedImages: []string{"epicwing/windows:*"},
		PortMin:       20000, PortMax: 40000,
		DataDir: filepath.Join(base, "servers"),
		Runtime: "process",
	})
	m.network = "none"
	m.stopPoll = 100 * time.Millisecond
	m.stopWait = 20 * time.Second
	return e, m
}

func waitLog(t *testing.T, e *procEngine, name, text string, limit time.Duration) string {
	t.Helper()
	deadline := time.Now().Add(limit)
	for time.Now().Before(deadline) {
		e.mu.Lock()
		s := e.servers[name]
		e.mu.Unlock()
		out, _, _ := s.logs.read(time.Time{}, -1)
		if strings.Contains(string(out), text) {
			return string(out)
		}
		time.Sleep(200 * time.Millisecond)
	}
	e.mu.Lock()
	out, _, _ := e.servers[name].logs.read(time.Time{}, 60)
	e.mu.Unlock()
	t.Fatalf("%q not in the console of %s after %s:\n%s", text, name, limit, out)
	return ""
}

const psEcho = `powershell -NoProfile -Command "'ready on {{SERVER_PORT}}'; while(($l=[Console]::In.ReadLine()) -ne $null){ if($l -eq 'stop'){ 'bye'; exit 0 }; 'got ' + $l }"`

func TestWindowsConsoleAndStop(t *testing.T) {
	e, m := winEngine(t)
	ctx := context.Background()
	spec := ContainerSpec{
		Name: "w1", Image: "epicwing/windows:base", Data: true, MemoryMB: 256, CPUs: 1,
		Ports: []PortMapping{{Host: 20001, Container: 20001, Proto: "tcp"}},
		Env:   map[string]string{"STARTUP": psEcho, "SERVER_PORT": "20001"},
	}
	if _, err := m.Create(ctx, spec); err != nil {
		t.Fatal(err)
	}
	if err := m.Start(ctx, "w1"); err != nil {
		t.Fatal(err)
	}
	waitLog(t, e, "w1", "ready on 20001", 30*time.Second)
	if err := m.writeLine(ctx, "w1", "hello"); err != nil {
		t.Fatal(err)
	}
	waitLog(t, e, "w1", "got hello", 10*time.Second)
	out, err := runDocker(ctx, "stats", "--no-stream", "--format", "{{.CPUPerc}}|{{.MemUsage}}|{{.NetIO}}", "w1")
	if err != nil {
		t.Fatal(err)
	}
	used, limit := parsePair(strings.SplitN(out, "|", 3)[1])
	if used <= 0 || limit != 256<<20 {
		t.Fatalf("stats = %q", out)
	}
	if err := m.StopWithCommand(ctx, "w1", "stop"); err != nil {
		t.Fatal(err)
	}
	if state, code, _ := m.Status(ctx, "w1"); state != "exited" || code != 0 {
		t.Fatalf("after stop: %s %d", state, code)
	}
}

func TestWindowsKillEndsTheTree(t *testing.T) {
	e, m := winEngine(t)
	ctx := context.Background()
	// cmd starts a second ping in the background: the whole tree must end.
	spec := ContainerSpec{
		Name: "w2", Image: "epicwing/windows:base", Data: true,
		Env: map[string]string{"STARTUP": `echo started & start /b ping -n 300 127.0.0.1 >nul & ping -n 300 127.0.0.1 >nul`},
	}
	if _, err := m.Create(ctx, spec); err != nil {
		t.Fatal(err)
	}
	if err := m.Start(ctx, "w2"); err != nil {
		t.Fatal(err)
	}
	waitLog(t, e, "w2", "started", 30*time.Second)
	if err := m.Kill(ctx, "w2"); err != nil {
		t.Fatal(err)
	}
	if state, _, _ := m.Status(ctx, "w2"); state != "exited" {
		t.Fatalf("state = %s", state)
	}
	// The job ends the whole tree: no ping may be left.
	time.Sleep(time.Second)
	if out, _ := exec.Command("tasklist", "/FI", "IMAGENAME eq PING.EXE", "/NH").Output(); strings.Contains(strings.ToLower(string(out)), "ping.exe") {
		t.Fatalf("ping is still running:\n%s", out)
	}
}

func TestWindowsMemoryLimit(t *testing.T) {
	e, m := winEngine(t)
	ctx := context.Background()
	// Allocates 400 MB in a job limited to 128 MB: the allocation must fail.
	spec := ContainerSpec{
		Name: "w3", Image: "epicwing/windows:base", Data: true, MemoryMB: 128,
		Env: map[string]string{"STARTUP": `powershell -NoProfile -Command "try { $a = New-Object byte[] 400000000; $a[0]=1; 'allocated' } catch { 'refused' }"`},
	}
	if _, err := m.Create(ctx, spec); err != nil {
		t.Fatal(err)
	}
	if err := m.Start(ctx, "w3"); err != nil {
		t.Fatal(err)
	}
	deadline := time.Now().Add(60 * time.Second)
	for time.Now().Before(deadline) {
		if state, _, _ := m.Status(ctx, "w3"); state == "exited" {
			break
		}
		time.Sleep(200 * time.Millisecond)
	}
	e.mu.Lock()
	out, _, _ := e.servers["w3"].logs.read(time.Time{}, -1)
	e.mu.Unlock()
	if strings.Contains(string(out), "allocated") {
		t.Fatalf("the memory limit did not hold:\n%s", out)
	}
}

func TestWindowsInstallScript(t *testing.T) {
	e, m := winEngine(t)
	spec := InstallSpec{
		Name: "w4", Image: "epicwing/windows:base", InstallerImage: "epicwing/windows:base",
		InstallerEntrypoint: "powershell",
		Env:                 map[string]string{"GREETING": "hi"},
		InstallScript:       "Set-Content -Path hello.txt -Value $env:GREETING\n'installed'\n",
	}
	logs, err := m.installStream(context.Background(), spec, nil)
	if err != nil {
		t.Fatalf("install: %v (%s)", err, logs)
	}
	raw, err := os.ReadFile(filepath.Join(e.dataDir, "w4", "hello.txt"))
	if err != nil || strings.TrimSpace(string(raw)) != "hi" {
		t.Fatalf("hello.txt = %q, %v", raw, err)
	}
	spec.InstallScript = "exit 4\n"
	if _, err := m.installStream(context.Background(), spec, nil); err == nil {
		t.Fatal("a failing script must fail the install")
	}
	spec.InstallerEntrypoint = "bash"
	if _, err := m.installStream(context.Background(), spec, nil); err == nil || !strings.Contains(err.Error(), "Windows egg") {
		t.Fatalf("bash egg: %v", err)
	}
}

// TestWindowsMinecraft downloads Java and Paper and runs a real server on a port,
// the way the panel does it. Only with EPICWING_E2E=1, it needs the internet.
func TestWindowsMinecraft(t *testing.T) {
	if os.Getenv("EPICWING_E2E") != "1" {
		t.Skip("set EPICWING_E2E=1")
	}
	e, m := winEngine(t)
	ctx := context.Background()
	dir := filepath.Join(e.dataDir, "mc")
	if err := os.MkdirAll(dir, 0o750); err != nil {
		t.Fatal(err)
	}
	if err := downloadPaper(ctx, filepath.Join(dir, "server.jar")); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "eula.txt"), []byte("eula=true\n"), 0o640); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "server.properties"), []byte("server-port=25000\nonline-mode=false\n"), 0o640); err != nil {
		t.Fatal(err)
	}
	spec := ContainerSpec{
		Name: "mc", Image: "epicwing/windows:java21", Data: true, MemoryMB: 2048, CPUs: 2,
		Ports: []PortMapping{{Host: 25000, Container: 25000, Proto: "tcp"}},
		Env: map[string]string{
			"STARTUP":        "java -Xms128M -XX:MaxRAMPercentage=80.0 -jar {{SERVER_JARFILE}} nogui",
			"SERVER_JARFILE": "server.jar",
		},
	}
	if _, err := m.Create(ctx, spec); err != nil {
		t.Fatal(err)
	}
	if err := m.Start(ctx, "mc"); err != nil {
		t.Fatal(err)
	}
	out := waitLog(t, e, "mc", "Done (", 6*time.Minute)
	if !strings.Contains(out, "-XX:MaxRAM=2048m") {
		t.Errorf("JAVA_TOOL_OPTIONS with MaxRAM missing:\n%s", out)
	}
	conn, err := net.DialTimeout("tcp", "127.0.0.1:25000", 5*time.Second)
	if err != nil {
		t.Fatalf("server not reachable: %v", err)
	}
	conn.Close()
	if err := m.StopWithCommand(ctx, "mc", "stop"); err != nil {
		t.Fatal(err)
	}
	if state, code, _ := m.Status(ctx, "mc"); state != "exited" || code != 0 {
		t.Fatalf("after stop: %s %d", state, code)
	}
}

func downloadPaper(ctx context.Context, target string) error {
	var build struct {
		Downloads map[string]struct {
			URL       string `json:"url"`
			Checksums struct {
				SHA256 string `json:"sha256"`
			} `json:"checksums"`
		} `json:"downloads"`
	}
	if err := getJSON(ctx, "https://fill.papermc.io/v3/projects/paper/versions/1.21.4/builds/latest", &build); err != nil {
		return err
	}
	d, ok := build.Downloads["server:default"]
	if !ok || d.URL == "" {
		return fmt.Errorf("no paper download")
	}
	resp, err := http.Get(d.URL)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	f, err := os.Create(target)
	if err != nil {
		return err
	}
	h := sha256.New()
	if _, err := io.Copy(io.MultiWriter(f, h), resp.Body); err != nil {
		f.Close()
		return err
	}
	if err := f.Close(); err != nil {
		return err
	}
	if got := hex.EncodeToString(h.Sum(nil)); got != d.Checksums.SHA256 {
		return fmt.Errorf("paper checksum %s, want %s", got, d.Checksums.SHA256)
	}
	return nil
}
