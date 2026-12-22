//go:build !windows

package main

import (
	"bufio"
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// useEngine turns on the process engine for one test, the way startEngine does on a
// Windows node, and returns a container manager that goes through it.
func useEngine(t *testing.T) (*procEngine, *containerManager) {
	t.Helper()
	base := t.TempDir()
	e, err := newProcEngine(filepath.Join(base, "servers"), filepath.Join(base, "state"), filepath.Join(base, "runtimes"))
	if err != nil {
		t.Fatal(err)
	}
	old := engine
	engine = e
	t.Cleanup(func() {
		for _, name := range e.names() {
			_ = e.stop(name, 0, true)
		}
		engine = old
	})
	m := newContainerManager(ContainerPolicy{
		AllowedImages: []string{"epicwing/windows:*"},
		PortMin:       20000, PortMax: 20100,
		DataDir: filepath.Join(base, "servers"),
		Runtime: "process",
	})
	m.network = "none"
	m.stopPoll = 20 * time.Millisecond
	m.stopWait = 3 * time.Second
	m.portProbe = func(string, string, int) bool { return false }
	return e, m
}

func (e *procEngine) names() []string {
	e.mu.Lock()
	defer e.mu.Unlock()
	var out []string
	for n := range e.servers {
		out = append(out, n)
	}
	return out
}

func waitFor(t *testing.T, what string, cond func() bool) {
	t.Helper()
	deadline := time.Now().Add(5 * time.Second)
	for time.Now().Before(deadline) {
		if cond() {
			return
		}
		time.Sleep(20 * time.Millisecond)
	}
	t.Fatalf("timed out waiting for %s", what)
}

// echoServer reads lines and answers them, "stop" ends it like a game server.
const echoServer = `echo "ready on {{SERVER_PORT}}"; while read line; do if [ "$line" = stop ]; then echo bye; exit 0; fi; echo "got $line"; done`

func testSpec(name string) ContainerSpec {
	return ContainerSpec{
		Name:  name,
		Image: procImagePrefix + "base",
		Ports: []PortMapping{{Host: 20001, Container: 20001, Proto: "tcp"}},
		Env:   map[string]string{"STARTUP": echoServer, "SERVER_PORT": "20001"},
		Data:  true,
	}
}

func TestProcEngineLifecycle(t *testing.T) {
	e, m := useEngine(t)
	ctx := context.Background()
	name := "srv1"
	if _, err := m.Create(ctx, testSpec(name)); err != nil {
		t.Fatal(err)
	}
	if err := m.requireManaged(ctx, name); err != nil {
		t.Fatalf("requireManaged: %v", err)
	}
	if state, _, err := m.Status(ctx, name); err != nil || state != "created" {
		t.Fatalf("status after create = %q, %v", state, err)
	}
	if names, err := m.ManagedNames(ctx); err != nil || len(names) != 1 || names[0] != name {
		t.Fatalf("ManagedNames = %v, %v", names, err)
	}
	if err := m.Start(ctx, name); err != nil {
		t.Fatal(err)
	}
	if state, _, _ := m.Status(ctx, name); state != "running" {
		t.Fatalf("status after start = %q", state)
	}
	if err := m.writeLine(ctx, name, "hello"); err != nil {
		t.Fatal(err)
	}
	waitFor(t, "console output", func() bool {
		out, _, _ := e.servers[name].logs.read(time.Time{}, -1)
		return strings.Contains(string(out), "ready on 20001") && strings.Contains(string(out), "got hello")
	})
	started, err := runDocker(ctx, "inspect", "-f", "{{.State.StartedAt}}", name)
	if err != nil || !strings.HasPrefix(started, "20") {
		t.Fatalf("StartedAt = %q, %v", started, err)
	}
	if err := m.StopWithCommand(ctx, name, "stop"); err != nil {
		t.Fatal(err)
	}
	state, code, _ := m.Status(ctx, name)
	if state != "exited" || code != 0 {
		t.Fatalf("after stop: %q %d", state, code)
	}
	if err := m.Remove(ctx, name); err != nil {
		t.Fatal(err)
	}
	if err := m.requireManaged(ctx, name); errorCode(classifyDockerError(err)) != codeContainerMissing {
		t.Fatalf("after remove: %v", err)
	}
}

func TestProcEngineStopFallsBackToKill(t *testing.T) {
	_, m := useEngine(t)
	ctx := context.Background()
	spec := testSpec("srv2")
	spec.Env["STARTUP"] = "sleep 60"
	if _, err := m.Create(ctx, spec); err != nil {
		t.Fatal(err)
	}
	if err := m.Start(ctx, "srv2"); err != nil {
		t.Fatal(err)
	}
	m.stopWait = 200 * time.Millisecond
	if err := m.StopWithCommand(ctx, "srv2", "stop"); err != nil {
		t.Fatal(err)
	}
	if state, _, _ := m.Status(ctx, "srv2"); state != "exited" {
		t.Fatalf("state = %q", state)
	}
}

// A child in the background still has the console output open after the server ended.
func TestProcEngineEndsWithALeftoverChild(t *testing.T) {
	old := procWaitDelay
	procWaitDelay = 100 * time.Millisecond
	t.Cleanup(func() { procWaitDelay = old })
	e, m := useEngine(t)
	ctx := context.Background()
	spec := testSpec("child-1")
	spec.Env["STARTUP"] = "sleep 60 & exit 0"
	if _, err := m.Create(ctx, spec); err != nil {
		t.Fatal(err)
	}
	if err := e.start(ctx, spec.Name); err != nil {
		t.Fatal(err)
	}
	waitFor(t, "the server to end", func() bool {
		state, code, err := m.Status(ctx, spec.Name)
		return err == nil && state == "exited" && code == 0
	})
}

func TestProcEngineRejectsDockerImages(t *testing.T) {
	_, m := useEngine(t)
	m.policy.AllowedImages = []string{"ghcr.io/pterodactyl/yolks:java_21"}
	spec := testSpec("srv3")
	spec.Image = "ghcr.io/pterodactyl/yolks:java_21"
	if _, err := m.Create(context.Background(), spec); err == nil || !strings.Contains(err.Error(), "cannot run on this node") {
		t.Fatalf("err = %v", err)
	}
}

func TestProcEngineEventsAndLogs(t *testing.T) {
	e, m := useEngine(t)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	events, waitEvents, err := dockerStream(ctx, "events", "--format", "{{json .}}")
	if err != nil {
		t.Fatal(err)
	}
	defer waitEvents()
	frames := make(chan map[string]any, 16)
	go func() {
		sc := bufio.NewScanner(events)
		for sc.Scan() {
			if f, ok := parseDockerEvent(sc.Bytes()); ok {
				frames <- f
			}
		}
	}()
	waitFor(t, "event subscriber", func() bool {
		e.mu.Lock()
		defer e.mu.Unlock()
		return len(e.subs) == 1
	})
	spec := testSpec("srv4")
	spec.Env["STARTUP"] = "echo one; echo two; echo three; exit 3"
	if _, err := m.Create(ctx, spec); err != nil {
		t.Fatal(err)
	}
	if err := m.Start(ctx, "srv4"); err != nil {
		t.Fatal(err)
	}
	var got []string
	timeout := time.After(5 * time.Second)
	for len(got) < 2 {
		select {
		case f := <-frames:
			got = append(got, f["state"].(string))
			if f["state"] == "exited" && f["exit_code"] != 3 {
				t.Fatalf("exit code = %v", f["exit_code"])
			}
		case <-timeout:
			t.Fatalf("events: %v", got)
		}
	}
	if got[0] != "running" || got[1] != "exited" {
		t.Fatalf("events = %v", got)
	}
	out, wait, err := dockerStream(ctx, "logs", "--tail", "2", "srv4")
	if err != nil {
		t.Fatal(err)
	}
	var buf strings.Builder
	sc := bufio.NewScanner(out)
	for sc.Scan() {
		buf.WriteString(sc.Text() + "\n")
	}
	wait()
	if buf.String() != "two\nthree\n" {
		t.Fatalf("tail = %q", buf.String())
	}
}

func TestProcEngineInstall(t *testing.T) {
	e, m := useEngine(t)
	spec := InstallSpec{
		Name: "srv5", Image: procImagePrefix + "base", InstallerImage: procImagePrefix + "base",
		InstallerEntrypoint: "/bin/sh",
		Env:                 map[string]string{"GREETING": "hi"},
		InstallScript:       "echo \"$GREETING\" > hello.txt\necho installed\n",
	}
	logs, err := m.installStream(context.Background(), spec, nil)
	if err != nil {
		t.Fatalf("install: %v (%s)", err, logs)
	}
	raw, err := os.ReadFile(filepath.Join(e.dataDir, "srv5", "hello.txt"))
	if err != nil || string(raw) != "hi\n" {
		t.Fatalf("hello.txt = %q, %v", raw, err)
	}
	spec.InstallScript = "exit 4\n"
	if _, err := m.installStream(context.Background(), spec, nil); err == nil {
		t.Fatal("a failing script must fail the install")
	}
}

func TestProcEngineResumesWantedServers(t *testing.T) {
	e, m := useEngine(t)
	ctx := context.Background()
	if _, err := m.Create(ctx, testSpec("srv6")); err != nil {
		t.Fatal(err)
	}
	if err := m.Start(ctx, "srv6"); err != nil {
		t.Fatal(err)
	}
	raw, _ := os.ReadFile(filepath.Join(e.stateDir, "srv6.json"))
	var st procState
	if json.Unmarshal(raw, &st) != nil || !st.Wanted {
		t.Fatalf("state file = %s", raw)
	}
	// A new engine on the same folders is what the agent sees after a reboot.
	_ = e.stop("srv6", 0, true)
	again, err := newProcEngine(e.dataDir, e.stateDir, e.runtimeDir)
	if err != nil {
		t.Fatal(err)
	}
	again.resume(ctx)
	defer func() { _ = again.stop("srv6", 0, false) }()
	again.mu.Lock()
	status := again.servers["srv6"].status
	again.mu.Unlock()
	if status != "running" {
		t.Fatalf("after resume: %q", status)
	}
}

func TestProcEngineStatsAndPorts(t *testing.T) {
	_, m := useEngine(t)
	ctx := context.Background()
	spec := testSpec("srv7")
	spec.MemoryMB = 512
	if _, err := m.Create(ctx, spec); err != nil {
		t.Fatal(err)
	}
	m.portProbe = func(_ string, _ string, port int) bool { return port == 20001 }
	if err := m.Start(ctx, "srv7"); err == nil || errorCode(err) != codePortInUse {
		t.Fatalf("busy port: %v", err)
	}
	m.portProbe = func(string, string, int) bool { return false }
	if err := m.Start(ctx, "srv7"); err != nil {
		t.Fatal(err)
	}
	out, err := runDocker(ctx, "stats", "--no-stream", "--format", "{{.CPUPerc}}|{{.MemUsage}}|{{.NetIO}}", "srv7")
	if err != nil {
		t.Fatal(err)
	}
	f := strings.SplitN(out, "|", 3)
	if len(f) != 3 {
		t.Fatalf("stats = %q", out)
	}
	if _, ok := parsePercent(f[0]); !ok {
		t.Fatalf("cpu = %q", f[0])
	}
	used, limit := parsePair(f[1])
	if limit != 512<<20 || used <= 0 {
		t.Fatalf("memory = %q (%d / %d)", f[1], used, limit)
	}

	// The stats loop asks for all servers at once with these formats.
	infos := inspectContainers(ctx, []string{"srv7"})
	if infos["srv7"].status != "running" || infos["srv7"].startedAt == "" {
		t.Fatalf("inspect for stats = %+v", infos)
	}
	usage := containerStats(ctx, []string{"srv7"})
	if u, ok := usage["srv7"]; !ok || u.memoryLimit != 512<<20 {
		t.Fatalf("stats by name = %+v", usage)
	}
}

func TestExpandStartup(t *testing.T) {
	got := expandStartup("java -Xmx{{SERVER_MEMORY}}M -jar {{SERVER_JARFILE}} {{MISSING}}", map[string]string{
		"SERVER_MEMORY": "1024", "SERVER_JARFILE": "server.jar",
	})
	if got != "java -Xmx1024M -jar server.jar " {
		t.Fatalf("got %q", got)
	}
}

func TestParseSince(t *testing.T) {
	now := time.Now()
	if got := parseSince(sinceArg(now)); !got.Equal(time.Unix(now.Unix(), int64(now.Nanosecond()))) {
		t.Fatalf("unix form: %v", got)
	}
	if got := parseSince(now.UTC().Format(time.RFC3339Nano)); !got.Equal(now) {
		t.Fatalf("rfc3339: %v vs %v", got, now)
	}
}

func TestLastLines(t *testing.T) {
	cases := map[int]string{0: "", 1: "c\n", 2: "b\nc\n", 5: "a\nb\nc\n"}
	for n, want := range cases {
		if got := string(lastLines([]byte("a\nb\nc\n"), n)); got != want {
			t.Errorf("lastLines(%d) = %q, want %q", n, got, want)
		}
	}
}
