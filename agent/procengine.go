package main

// The process engine runs game servers as plain processes instead of Docker
// containers. It is used on Windows, where Linux images cannot run. It answers the
// docker commands the rest of the agent sends, so console, stats, power actions,
// files and backups work the same on both kinds of nodes.

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"sync"
	"text/template"
	"time"
)

// engine is nil on Docker nodes.
var engine *procEngine

const (
	procLogLimit   = 2 << 20 // console bytes kept per server
	procStateExt   = ".json"
	procKillWait   = 10 * time.Second
	procRuntimeEnv = "EPICWING_RUNTIME"
)

// A child that keeps the output open must not keep Wait from returning.
var procWaitDelay = 5 * time.Second

var placeholderRe = regexp.MustCompile(`\{\{([A-Za-z_][A-Za-z0-9_]*)\}\}`)

// procState is kept on disk, so servers survive a restart of the agent or of Windows.
type procState struct {
	Spec ContainerSpec `json:"spec"`
	// Wanted is true while the server should run. It is set by start and cleared by
	// stop and kill, so servers come back after a reboot.
	Wanted bool `json:"wanted"`
}

type procServer struct {
	state     procState
	status    string // created, running, exited
	exitCode  int
	startedAt time.Time
	stdin     io.WriteCloser
	proc      *os.Process
	limits    procLimits
	done      chan struct{}
	logs      *logBuffer
	cpuPrev   time.Duration
	cpuAt     time.Time
}

type procEngine struct {
	mu         sync.Mutex
	dataDir    string
	stateDir   string
	runtimeDir string
	servers    map[string]*procServer
	subs       map[chan []byte]struct{}
	// runtimes resolves an image to extra PATH entries and env, see procruntime.go.
	runtimes func(ctx context.Context, image string, pull bool) (procRuntime, error)
}

func newProcEngine(dataDir, stateDir, runtimeDir string) (*procEngine, error) {
	for _, dir := range []string{dataDir, stateDir, runtimeDir} {
		if err := os.MkdirAll(dir, 0o750); err != nil {
			return nil, err
		}
	}
	e := &procEngine{
		dataDir:    dataDir,
		stateDir:   stateDir,
		runtimeDir: runtimeDir,
		servers:    map[string]*procServer{},
		subs:       map[chan []byte]struct{}{},
	}
	e.runtimes = e.resolveRuntime
	entries, err := os.ReadDir(stateDir)
	if err != nil {
		return nil, err
	}
	for _, entry := range entries {
		name := strings.TrimSuffix(entry.Name(), procStateExt)
		if entry.IsDir() || !strings.HasSuffix(entry.Name(), procStateExt) || !containerNameRe.MatchString(name) {
			continue
		}
		raw, err := os.ReadFile(filepath.Join(stateDir, entry.Name()))
		if err != nil {
			continue
		}
		var st procState
		if json.Unmarshal(raw, &st) != nil || st.Spec.Name != name {
			log.Printf("process engine: ignoring broken state file %s", entry.Name())
			continue
		}
		e.servers[name] = &procServer{state: st, status: "exited", logs: newLogBuffer()}
	}
	return e, nil
}

// resume starts the servers that were running when the agent stopped.
func (e *procEngine) resume(ctx context.Context) {
	e.mu.Lock()
	var names []string
	for name, s := range e.servers {
		if s.state.Wanted {
			names = append(names, name)
		}
	}
	e.mu.Unlock()
	sort.Strings(names)
	for _, name := range names {
		if err := e.start(ctx, name); err != nil {
			log.Printf("process engine: starting %s again failed: %v", name, err)
		}
	}
}

func noSuch(name string) error {
	return fmt.Errorf("Error: No such container: %s", name)
}

func (e *procEngine) get(name string) (*procServer, error) {
	s, ok := e.servers[name]
	if !ok {
		return nil, noSuch(name)
	}
	return s, nil
}

func (e *procEngine) saveLocked(s *procServer) error {
	raw, err := json.Marshal(s.state)
	if err != nil {
		return err
	}
	file := filepath.Join(e.stateDir, s.state.Spec.Name+procStateExt)
	tmp := file + ".tmp"
	if err := os.WriteFile(tmp, raw, 0o600); err != nil {
		return err
	}
	return os.Rename(tmp, file)
}

// publish sends a docker style event line to everyone following the events.
func (e *procEngine) publish(action, name string, exitCode int) {
	attrs := map[string]string{"name": name}
	if action == "die" {
		attrs["exitCode"] = strconv.Itoa(exitCode)
	}
	line, _ := json.Marshal(map[string]any{
		"Type": "container", "Action": action, "status": action,
		"Actor": map[string]any{"ID": name, "Attributes": attrs},
		"time":  time.Now().Unix(),
	})
	for ch := range e.subs {
		select {
		case ch <- line:
		default:
		}
	}
}

// create registers a server. An existing server of the same name must be removed first.
func (e *procEngine) create(ctx context.Context, spec ContainerSpec) (string, error) {
	if _, err := e.runtimes(ctx, spec.Image, true); err != nil {
		return "", err
	}
	e.mu.Lock()
	defer e.mu.Unlock()
	if _, ok := e.servers[spec.Name]; ok {
		return "", fmt.Errorf("Conflict. The container name %q is already in use", spec.Name)
	}
	s := &procServer{state: procState{Spec: spec}, status: "created", logs: newLogBuffer()}
	if err := e.saveLocked(s); err != nil {
		return "", err
	}
	e.servers[spec.Name] = s
	e.publish("create", spec.Name, 0)
	return spec.Name, nil
}

// expandStartup fills in {{VAR}} like the entrypoint of the Yolks images does.
func expandStartup(startup string, env map[string]string) string {
	return placeholderRe.ReplaceAllStringFunc(startup, func(m string) string {
		key := placeholderRe.FindStringSubmatch(m)[1]
		if v, ok := env[key]; ok {
			return v
		}
		return ""
	})
}

// processEnv is the environment of a server: a small base from the agent, the
// runtime and the server's own variables.
func (e *procEngine) processEnv(spec ContainerSpec, rt procRuntime, dir string) []string {
	env := map[string]string{}
	for _, key := range baseEnvKeys {
		if v, ok := os.LookupEnv(key); ok {
			env[strings.ToUpper(key)] = v
		}
	}
	for k, v := range rt.Env {
		env[k] = v
	}
	if len(rt.Path) > 0 {
		env["PATH"] = strings.Join(rt.Path, string(os.PathListSeparator)) + string(os.PathListSeparator) + env["PATH"]
	}
	for k, v := range spec.Env {
		env[k] = v
	}
	env["HOME"] = dir
	env["SERVER_DIR"] = dir
	env[procRuntimeEnv] = "process"
	// Java does not see the job object limit. MaxRAM makes MaxRAMPercentage in the
	// start command relative to the server's memory and not to the whole machine.
	if spec.MemoryMB > 0 {
		opt := fmt.Sprintf("-XX:MaxRAM=%dm", spec.MemoryMB)
		if old := env["JAVA_TOOL_OPTIONS"]; old != "" {
			opt = old + " " + opt
		}
		env["JAVA_TOOL_OPTIONS"] = opt
	}
	out := make([]string, 0, len(env))
	for k, v := range env {
		out = append(out, k+"="+v)
	}
	sort.Strings(out)
	return out
}

func (e *procEngine) start(ctx context.Context, name string) error {
	e.mu.Lock()
	s, err := e.get(name)
	if err != nil {
		e.mu.Unlock()
		return err
	}
	if s.status == "running" {
		e.mu.Unlock()
		return nil
	}
	spec := s.state.Spec
	e.mu.Unlock()

	rt, err := e.runtimes(ctx, spec.Image, true)
	if err != nil {
		return err
	}
	dir := filepath.Join(e.dataDir, name)
	if err := os.MkdirAll(dir, 0o750); err != nil {
		return err
	}
	line := strings.TrimSpace(expandStartup(spec.Env["STARTUP"], spec.Env))
	if line == "" {
		return errors.New("the server has no start command")
	}
	cmd := shellCommand(line)
	cmd.Dir = dir
	cmd.Env = e.processEnv(spec, rt, dir)
	stdin, err := cmd.StdinPipe()
	if err != nil {
		return err
	}
	e.mu.Lock()
	logs := s.logs
	e.mu.Unlock()
	cmd.Stdout = logs
	cmd.Stderr = logs
	cmd.WaitDelay = procWaitDelay
	prepareProcess(cmd)
	if err := cmd.Start(); err != nil {
		return fmt.Errorf("starting the server: %w", err)
	}
	limits, err := applyLimits(cmd.Process, spec.MemoryMB, spec.CPUs)
	if err != nil {
		_ = cmd.Process.Kill()
		_ = cmd.Wait()
		return fmt.Errorf("setting the limits: %w", err)
	}
	done := make(chan struct{})
	e.mu.Lock()
	s.status = "running"
	s.exitCode = 0
	s.startedAt = time.Now().UTC()
	s.stdin = stdin
	s.proc = cmd.Process
	s.limits = limits
	s.done = done
	s.cpuPrev, s.cpuAt = 0, time.Time{}
	s.state.Wanted = true
	if err := e.saveLocked(s); err != nil {
		log.Printf("process engine: saving %s: %v", name, err)
	}
	e.publish("start", name, 0)
	e.mu.Unlock()

	go func() {
		waitErr := cmd.Wait()
		if errors.Is(waitErr, exec.ErrWaitDelay) {
			waitErr = nil // the server itself ended without an error
		}
		code := 0
		if waitErr != nil {
			code = 1
			var exit *exec.ExitError
			if errors.As(waitErr, &exit) {
				code = exit.ExitCode()
			}
		}
		// Children that are still running end with the server.
		limits.kill()
		limits.close()
		e.mu.Lock()
		s.status = "exited"
		s.exitCode = code
		s.stdin = nil
		s.proc = nil
		s.limits = nil
		e.publish("die", name, code)
		e.mu.Unlock()
		close(done)
	}()
	return nil
}

// stop ends a server: Ctrl+Break/SIGTERM first, the whole process tree after grace.
func (e *procEngine) stop(name string, grace time.Duration, wanted bool) error {
	e.mu.Lock()
	s, err := e.get(name)
	if err != nil {
		e.mu.Unlock()
		return err
	}
	s.state.Wanted = wanted
	_ = e.saveLocked(s)
	if s.status != "running" {
		e.mu.Unlock()
		return nil
	}
	proc, limits, done := s.proc, s.limits, s.done
	e.mu.Unlock()
	if grace > 0 && interruptProcess(proc) {
		select {
		case <-done:
			return nil
		case <-time.After(grace):
		}
	}
	limits.kill()
	_ = proc.Kill()
	select {
	case <-done:
		return nil
	case <-time.After(procKillWait):
		return errors.New("the server did not stop")
	}
}

func (e *procEngine) remove(name string) error {
	if err := e.stop(name, 0, false); err != nil {
		var missing bool
		e.mu.Lock()
		_, missing = e.servers[name]
		e.mu.Unlock()
		if !missing {
			return err
		}
	}
	e.mu.Lock()
	defer e.mu.Unlock()
	if _, err := e.get(name); err != nil {
		return err
	}
	delete(e.servers, name)
	if err := os.Remove(filepath.Join(e.stateDir, name+procStateExt)); err != nil && !os.IsNotExist(err) {
		return err
	}
	e.publish("destroy", name, 0)
	return nil
}

// writeStdin writes one line to the server console.
func (e *procEngine) writeStdin(name, line string) error {
	e.mu.Lock()
	s, err := e.get(name)
	if err != nil {
		e.mu.Unlock()
		return err
	}
	w := s.stdin
	e.mu.Unlock()
	if w == nil {
		return errors.New("the server is not running")
	}
	_, err = io.WriteString(w, strings.ReplaceAll(line, "\n", consoleNewline))
	return err
}

// inspectData has the fields of docker inspect that the agent reads.
type inspectData struct {
	ID     string `json:"Id"`
	Name   string
	Config struct {
		Labels map[string]string
	}
	State struct {
		Status    string
		Running   bool
		ExitCode  int
		StartedAt string
		Pid       int // always 0: no network namespace to read on Windows
	}
	HostConfig struct {
		PortBindings map[string][]map[string]string
	}
}

func (e *procEngine) inspectLocked(s *procServer) inspectData {
	var d inspectData
	d.ID = s.state.Spec.Name
	d.Name = "/" + s.state.Spec.Name
	d.Config.Labels = map[string]string{managedLabel: "true"}
	d.State.Status = s.status
	d.State.Running = s.status == "running"
	d.State.ExitCode = s.exitCode
	if !s.startedAt.IsZero() {
		d.State.StartedAt = s.startedAt.Format(time.RFC3339Nano)
	} else {
		d.State.StartedAt = "0001-01-01T00:00:00Z"
	}
	d.HostConfig.PortBindings = map[string][]map[string]string{}
	for _, p := range s.state.Spec.Ports {
		key := fmt.Sprintf("%d/%s", p.Container, p.Proto)
		d.HostConfig.PortBindings[key] = append(d.HostConfig.PortBindings[key],
			map[string]string{"HostIp": p.IP, "HostPort": strconv.Itoa(p.Host)})
	}
	return d
}

func renderFormat(format string, data any) (string, error) {
	tpl, err := template.New("f").Funcs(template.FuncMap{
		"json": func(v any) (string, error) {
			b, err := json.Marshal(v)
			return string(b), err
		},
	}).Parse(format)
	if err != nil {
		return "", err
	}
	var buf bytes.Buffer
	if err := tpl.Execute(&buf, data); err != nil {
		return "", err
	}
	return buf.String(), nil
}

// flagValue reads --name value / -n value / --name=value from docker style args.
func splitArgs(args []string, valued map[string]bool) (flags map[string][]string, rest []string) {
	flags = map[string][]string{}
	for i := 0; i < len(args); i++ {
		a := args[i]
		if !strings.HasPrefix(a, "-") || a == "-" {
			rest = append(rest, a)
			continue
		}
		if k, v, ok := strings.Cut(a, "="); ok {
			flags[k] = append(flags[k], v)
			continue
		}
		if valued[a] && i+1 < len(args) {
			flags[a] = append(flags[a], args[i+1])
			i++
			continue
		}
		flags[a] = append(flags[a], "")
	}
	return flags, rest
}

func formatOf(flags map[string][]string) string {
	for _, k := range []string{"--format", "-f"} {
		if v := flags[k]; len(v) > 0 {
			return v[len(v)-1]
		}
	}
	return ""
}

// valuedFlags lists the flags that take a value, per command. -f is --format for
// inspect but --force for rm and --follow for logs.
func valuedFlags(cmd string) map[string]bool {
	v := map[string]bool{"--format": true, "--filter": true, "--since": true, "--tail": true, "--time": true}
	switch cmd {
	case "inspect", "stats", "ps", "image":
		v["-f"] = true
	case "stop":
		v["-t"] = true
	case "logs":
		v["-n"] = true
	}
	return v
}

// run answers one docker command.
func (e *procEngine) run(ctx context.Context, args ...string) (string, error) {
	if len(args) == 0 {
		return "", errors.New("no command")
	}
	cmd, args := args[0], args[1:]
	flags, rest := splitArgs(args, valuedFlags(cmd))
	switch cmd {
	case "inspect":
		return e.cmdInspect(formatOf(flags), rest)
	case "ps":
		return e.cmdPs(flags)
	case "start":
		for _, name := range rest {
			if err := e.start(ctx, name); err != nil {
				return "", err
			}
		}
		return strings.Join(rest, "\n"), nil
	case "stop":
		grace := stopGraceSecs
		if v := append(flags["-t"], flags["--time"]...); len(v) > 0 {
			grace, _ = strconv.Atoi(v[len(v)-1])
		}
		for _, name := range rest {
			if err := e.stop(name, time.Duration(grace)*time.Second, false); err != nil {
				return "", err
			}
		}
		return strings.Join(rest, "\n"), nil
	case "kill":
		for _, name := range rest {
			if err := e.stop(name, 0, false); err != nil {
				return "", err
			}
		}
		return strings.Join(rest, "\n"), nil
	case "rm":
		for _, name := range rest {
			if err := e.remove(name); err != nil {
				return "", err
			}
		}
		return strings.Join(rest, "\n"), nil
	case "image":
		if len(rest) >= 2 && rest[0] == "inspect" {
			if _, err := e.runtimes(ctx, rest[1], false); err != nil {
				return "", fmt.Errorf("Error: No such image: %s", rest[1])
			}
			return rest[1], nil
		}
	case "pull":
		if len(rest) == 1 {
			_, err := e.runtimes(ctx, rest[0], true)
			return rest[0], err
		}
	case "network":
		// Process servers have no Docker networks. Every network call succeeds, so
		// the server network checks pass.
		return "", nil
	case "stats":
		return e.cmdStats(formatOf(flags), rest)
	}
	return "", fmt.Errorf("docker %s is not available on this node", cmd)
}

func (e *procEngine) cmdInspect(format string, names []string) (string, error) {
	e.mu.Lock()
	defer e.mu.Unlock()
	var lines []string
	for _, name := range names {
		s, err := e.get(name)
		if err != nil {
			return "", err
		}
		data := e.inspectLocked(s)
		if format == "" {
			b, _ := json.Marshal([]inspectData{data})
			lines = append(lines, string(b))
			continue
		}
		out, err := renderFormat(format, data)
		if err != nil {
			return "", err
		}
		lines = append(lines, out)
	}
	return strings.TrimSpace(strings.Join(lines, "\n")), nil
}

func (e *procEngine) cmdPs(flags map[string][]string) (string, error) {
	e.mu.Lock()
	defer e.mu.Unlock()
	all := len(flags["-a"]) > 0 || len(flags["-aq"]) > 0 || len(flags["--all"]) > 0
	quiet := len(flags["-q"]) > 0 || len(flags["-aq"]) > 0
	var names []string
	for name, s := range e.servers {
		if all || s.status == "running" {
			names = append(names, name)
		}
	}
	sort.Strings(names)
	format := formatOf(flags)
	if quiet || format == "" || strings.Contains(format, ".Names") || strings.Contains(format, ".ID") {
		return strings.Join(names, "\n"), nil
	}
	return "", fmt.Errorf("unsupported ps format %q", format)
}

// cmdStats prints CPU, memory and network like docker stats --no-stream.
func (e *procEngine) cmdStats(format string, names []string) (string, error) {
	var lines []string
	for _, name := range names {
		e.mu.Lock()
		s, err := e.get(name)
		if err != nil {
			e.mu.Unlock()
			return "", err
		}
		limits := s.limits
		memLimit := int64(s.state.Spec.MemoryMB) << 20
		prev, prevAt := s.cpuPrev, s.cpuAt
		e.mu.Unlock()
		var cpu float64
		var mem int64
		if limits != nil {
			used, now := limits.cpuTime(), time.Now()
			if !prevAt.IsZero() && now.After(prevAt) && used >= prev {
				cpu = float64(used-prev) / float64(now.Sub(prevAt)) * 100
			}
			mem = limits.memory()
			e.mu.Lock()
			s.cpuPrev, s.cpuAt = used, now
			e.mu.Unlock()
		}
		if memLimit == 0 {
			if total, _, err := readMeminfo(); err == nil {
				memLimit = int64(total) * 1024
			}
		}
		data := map[string]string{
			"Name":     name,
			"CPUPerc":  fmt.Sprintf("%.2f%%", cpu),
			"MemUsage": fmt.Sprintf("%dB / %dB", mem, memLimit),
			"NetIO":    "0B / 0B",
		}
		out, err := renderFormat(format, data)
		if err != nil {
			return "", err
		}
		lines = append(lines, out)
	}
	return strings.Join(lines, "\n"), nil
}

// stream runs a docker command that writes its output over time (logs, events)
// and returns when it ends or ctx is cancelled.
func (e *procEngine) stream(ctx context.Context, args []string, out io.Writer) error {
	if len(args) == 0 {
		return errors.New("no command")
	}
	flags, rest := splitArgs(args[1:], valuedFlags(args[0]))
	switch args[0] {
	case "logs":
		if len(rest) != 1 {
			return errors.New("logs needs one container")
		}
		return e.followLogs(ctx, rest[0], flags, out)
	case "events":
		ch := make(chan []byte, 64)
		e.mu.Lock()
		e.subs[ch] = struct{}{}
		e.mu.Unlock()
		defer func() {
			e.mu.Lock()
			delete(e.subs, ch)
			e.mu.Unlock()
		}()
		for {
			select {
			case <-ctx.Done():
				return nil
			case line := <-ch:
				if _, err := out.Write(append(line, '\n')); err != nil {
					return err
				}
			}
		}
	}
	return fmt.Errorf("docker %s is not available on this node", args[0])
}

// parseSince accepts the forms the agent passes: unix seconds with fraction, or RFC 3339.
func parseSince(v string) time.Time {
	if v == "" {
		return time.Time{}
	}
	if t, err := time.Parse(time.RFC3339Nano, v); err == nil {
		return t
	}
	if sec, frac, ok := strings.Cut(v, "."); ok || sec != "" {
		s, err := strconv.ParseInt(sec, 10, 64)
		if err == nil {
			n, _ := strconv.ParseInt((frac + "000000000")[:9], 10, 64)
			return time.Unix(s, n)
		}
	}
	return time.Time{}
}

func (e *procEngine) followLogs(ctx context.Context, name string, flags map[string][]string, out io.Writer) error {
	e.mu.Lock()
	s, err := e.get(name)
	if err != nil {
		e.mu.Unlock()
		return err
	}
	logs, done, running := s.logs, s.done, s.status == "running"
	e.mu.Unlock()
	var since time.Time
	if v := flags["--since"]; len(v) > 0 {
		since = parseSince(v[len(v)-1])
	}
	tail := -1
	if v := append(flags["--tail"], flags["-n"]...); len(v) > 0 && v[len(v)-1] != "all" {
		tail, _ = strconv.Atoi(v[len(v)-1])
	}
	history, next, wake := logs.read(since, tail)
	if len(history) > 0 {
		if _, err := out.Write(history); err != nil {
			return err
		}
	}
	if len(flags["--follow"]) == 0 && len(flags["-f"]) == 0 {
		return nil
	}
	if !running {
		return nil
	}
	for {
		select {
		case <-ctx.Done():
			return nil
		case <-done:
			chunk, _, _ := logs.from(next)
			if len(chunk) > 0 {
				_, _ = out.Write(chunk)
			}
			return nil
		case <-wake:
		}
		var chunk []byte
		chunk, next, wake = logs.from(next)
		if len(chunk) > 0 {
			if _, err := out.Write(chunk); err != nil {
				return err
			}
		}
	}
}

// logBuffer keeps the last console output of a server with the time it arrived.
type logBuffer struct {
	mu     sync.Mutex
	chunks []logChunk
	size   int
	seq    int64 // number of the first chunk in chunks
	wake   chan struct{}
}

type logChunk struct {
	at   time.Time
	data []byte
}

func newLogBuffer() *logBuffer {
	return &logBuffer{wake: make(chan struct{})}
}

func (b *logBuffer) Write(p []byte) (int, error) {
	if len(p) == 0 {
		return 0, nil
	}
	b.mu.Lock()
	b.chunks = append(b.chunks, logChunk{at: time.Now(), data: append([]byte(nil), p...)})
	b.size += len(p)
	for b.size > procLogLimit && len(b.chunks) > 1 {
		b.size -= len(b.chunks[0].data)
		b.chunks = b.chunks[1:]
		b.seq++
	}
	close(b.wake)
	b.wake = make(chan struct{})
	b.mu.Unlock()
	return len(p), nil
}

// read returns the output since a time, cut to the last tail lines (tail < 0: all),
// the position after it and a channel that closes on new output.
func (b *logBuffer) read(since time.Time, tail int) ([]byte, int64, <-chan struct{}) {
	b.mu.Lock()
	defer b.mu.Unlock()
	var out []byte
	for _, c := range b.chunks {
		if !since.IsZero() && c.at.Before(since) {
			continue
		}
		out = append(out, c.data...)
	}
	if tail >= 0 {
		out = lastLines(out, tail)
	}
	return out, b.seq + int64(len(b.chunks)), b.wake
}

func (b *logBuffer) from(pos int64) ([]byte, int64, <-chan struct{}) {
	b.mu.Lock()
	defer b.mu.Unlock()
	start := int(pos - b.seq)
	if start < 0 {
		start = 0
	}
	var out []byte
	for i := start; i < len(b.chunks); i++ {
		out = append(out, b.chunks[i].data...)
	}
	return out, b.seq + int64(len(b.chunks)), b.wake
}

func lastLines(data []byte, n int) []byte {
	if n == 0 {
		return nil
	}
	end := len(data)
	if end > 0 && data[end-1] == '\n' {
		end--
	}
	count := 0
	for i := end - 1; i >= 0; i-- {
		if data[i] == '\n' {
			count++
			if count == n {
				return data[i+1:]
			}
		}
	}
	return data
}

// install runs the egg's install script in the server folder.
func (e *procEngine) install(ctx context.Context, spec InstallSpec, stdout, stderr io.Writer) error {
	rt, err := e.runtimes(ctx, spec.Image, true)
	if err != nil {
		return err
	}
	if _, err := e.runtimes(ctx, spec.InstallerImage, true); err != nil {
		return err
	}
	dir := filepath.Join(e.dataDir, spec.Name)
	if err := os.MkdirAll(dir, 0o750); err != nil {
		return err
	}
	script, err := os.CreateTemp(e.stateDir, spec.Name+"-install-*"+scriptExt(spec.InstallerEntrypoint))
	if err != nil {
		return err
	}
	defer os.Remove(script.Name())
	if _, err := script.WriteString(spec.InstallScript); err != nil {
		script.Close()
		return err
	}
	if err := script.Close(); err != nil {
		return err
	}
	cmd, err := installCommand(ctx, spec.InstallerEntrypoint, script.Name())
	if err != nil {
		return err
	}
	cmd.Dir = dir
	cmd.Env = e.processEnv(ContainerSpec{Image: spec.Image, Env: spec.Env, MemoryMB: spec.MemoryMB}, rt, dir)
	cmd.Stdout, cmd.Stderr = stdout, stderr
	cmd.WaitDelay = procWaitDelay
	prepareProcess(cmd)
	if err := cmd.Start(); err != nil {
		return err
	}
	limits, err := applyLimits(cmd.Process, spec.MemoryMB, spec.CPUs)
	if err != nil {
		_ = cmd.Process.Kill()
		_ = cmd.Wait()
		return err
	}
	defer limits.close()
	err = cmd.Wait()
	limits.kill()
	if errors.Is(err, exec.ErrWaitDelay) {
		return nil
	}
	return err
}

func scriptExt(entrypoint string) string {
	switch strings.ToLower(filepath.Base(entrypoint)) {
	case "powershell", "powershell.exe", "pwsh", "pwsh.exe":
		return ".ps1"
	case "cmd", "cmd.exe":
		return ".cmd"
	}
	return ".sh"
}
