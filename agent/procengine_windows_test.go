//go:build windows

package main

import (
	"context"
	"encoding/json"
	"fmt"
	"net"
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
		e.mu.Lock()
		exited := s.status == "exited"
		e.mu.Unlock()
		if exited {
			break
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

// windowsEgg is the part of a bundled Windows egg that the test needs.
type windowsEgg struct {
	Name    string            `json:"name"`
	Images  map[string]string `json:"docker_images"`
	Startup string            `json:"startup"`
	Config  struct {
		Startup string `json:"startup"`
		Stop    string `json:"stop"`
	} `json:"config"`
	Scripts struct {
		Installation struct {
			Script     string `json:"script"`
			Container  string `json:"container"`
			Entrypoint string `json:"entrypoint"`
		} `json:"installation"`
	} `json:"scripts"`
	Variables []struct {
		Env     string `json:"env_variable"`
		Default string `json:"default_value"`
	} `json:"variables"`
}

func loadWindowsEgg(t *testing.T, file string) windowsEgg {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join("..", "backend", "fixtures", "eggs", file))
	if err != nil {
		t.Fatal(err)
	}
	var egg windowsEgg
	if err := json.Unmarshal(raw, &egg); err != nil {
		t.Fatal(err)
	}
	return egg
}

func (egg windowsEgg) firstImage() string {
	best := ""
	for _, image := range egg.Images {
		if best == "" || image < best {
			best = image
		}
	}
	return best
}

// runEgg installs and starts an egg the way the panel does: variables, install
// script in the installer image, then the start command in the egg's image.
func runEgg(t *testing.T, e *procEngine, m *containerManager, name string, egg windowsEgg, image string, port int, prepare func(dir string)) {
	t.Helper()
	ctx := context.Background()
	env := map[string]string{"SERVER_MEMORY": "2048", "SERVER_IP": "0.0.0.0", "SERVER_PORT": fmt.Sprint(port)}
	for _, v := range egg.Variables {
		env[v.Env] = v.Default
	}
	inst := InstallSpec{
		Name: name, Image: image, InstallerImage: egg.Scripts.Installation.Container,
		InstallerEntrypoint: egg.Scripts.Installation.Entrypoint,
		Env:                 env, MemoryMB: 2048,
		InstallScript: strings.ReplaceAll(egg.Scripts.Installation.Script, "\r\n", "\n"),
	}
	if logs, err := m.installStream(ctx, inst, nil); err != nil {
		t.Fatalf("%s: install failed: %v\n%s", egg.Name, err, logs)
	}
	if prepare != nil {
		prepare(filepath.Join(e.dataDir, name))
	}
	env["STARTUP"] = egg.Startup
	spec := ContainerSpec{
		Name: name, Image: image, Data: true, MemoryMB: 2048, CPUs: 2, Env: env,
		Ports: []PortMapping{{Host: port, Container: port, Proto: "tcp"}},
	}
	if _, err := m.Create(ctx, spec); err != nil {
		t.Fatal(err)
	}
	if err := m.Start(ctx, name); err != nil {
		t.Fatal(err)
	}
}

func minecraftPrepare(port int) func(string) {
	return func(dir string) {
		// The panel writes these: the EULA from the prompt, the port from the egg's
		// config files.
		_ = os.WriteFile(filepath.Join(dir, "eula.txt"), []byte("eula=true\n"), 0o640)
		props := fmt.Sprintf("server-port=%d\nonline-mode=false\n", port)
		_ = os.WriteFile(filepath.Join(dir, "server.properties"), []byte(props), 0o640)
	}
}

func testMinecraftEgg(t *testing.T, file string, port int) {
	if os.Getenv("EPICWING_E2E") != "1" {
		t.Skip("set EPICWING_E2E=1")
	}
	e, m := winEngine(t)
	egg := loadWindowsEgg(t, file)
	var done struct {
		Done string `json:"done"`
	}
	_ = json.Unmarshal([]byte(egg.Config.Startup), &done)
	runEgg(t, e, m, "mc", egg, "epicwing/windows:java25", port, minecraftPrepare(port))
	out := waitLog(t, e, "mc", done.Done, 6*time.Minute)
	if !strings.Contains(out, "-XX:MaxRAM=2048m") {
		t.Errorf("JAVA_TOOL_OPTIONS with MaxRAM missing:\n%s", out)
	}
	conn, err := net.DialTimeout("tcp", fmt.Sprintf("127.0.0.1:%d", port), 5*time.Second)
	if err != nil {
		t.Fatalf("server not reachable: %v", err)
	}
	conn.Close()
	ctx := context.Background()
	if err := m.StopWithCommand(ctx, "mc", egg.Config.Stop); err != nil {
		t.Fatal(err)
	}
	if state, code, _ := m.Status(ctx, "mc"); state != "exited" || code != 0 {
		t.Fatalf("after stop: %s %d", state, code)
	}
}

func TestWindowsEggPaper(t *testing.T) { testMinecraftEgg(t, "windows-minecraft-paper.json", 25000) }
func TestWindowsEggVanilla(t *testing.T) {
	testMinecraftEgg(t, "windows-minecraft-vanilla.json", 25001)
}

func TestWindowsEggNodeBot(t *testing.T) {
	if os.Getenv("EPICWING_E2E") != "1" {
		t.Skip("set EPICWING_E2E=1")
	}
	e, m := winEngine(t)
	egg := loadWindowsEgg(t, "windows-discord-bot-nodejs.json")
	runEgg(t, e, m, "bot", egg, egg.firstImage(), 25002, func(dir string) {
		pkg := `{"name":"bot","version":"1.0.0","dependencies":{"ms":"2.1.3"}}`
		bot := "const ms = require('ms'); console.log('bot ready ' + ms('2 days'));\n" +
			"process.stdin.on('data', d => { if (d.toString().trim() === 'quit') process.exit(0); });\n"
		_ = os.WriteFile(filepath.Join(dir, "package.json"), []byte(pkg), 0o640)
		_ = os.WriteFile(filepath.Join(dir, "index.js"), []byte(bot), 0o640)
	})
	waitLog(t, e, "bot", "bot ready 172800000", 4*time.Minute)
	ctx := context.Background()
	if err := m.StopWithCommand(ctx, "bot", "quit"); err != nil {
		t.Fatal(err)
	}
	if state, _, _ := m.Status(ctx, "bot"); state != "exited" {
		t.Fatalf("after stop: %s", state)
	}
}
