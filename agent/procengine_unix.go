//go:build !windows

package main

import (
	"context"
	"os"
	"os/exec"
	"strconv"
	"strings"
	"syscall"
	"time"
)

// The process engine is meant for Windows. On Linux it only runs in tests, with
// process groups instead of job objects and without memory or CPU limits.

var baseEnvKeys = []string{"PATH", "LANG", "TZ", "TMPDIR"}

const consoleNewline = "\n"

func shellCommand(line string) *exec.Cmd {
	return exec.Command("/bin/sh", "-c", line)
}

func installCommand(ctx context.Context, entrypoint, script string) (*exec.Cmd, error) {
	shell := entrypoint
	if shell == "" {
		shell = "/bin/sh"
	}
	return exec.CommandContext(ctx, shell, script), nil
}

func prepareProcess(cmd *exec.Cmd) {
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
}

// interruptProcess asks the server to end and reports whether that was possible.
func interruptProcess(p *os.Process) bool {
	return syscall.Kill(-p.Pid, syscall.SIGTERM) == nil
}

type procLimits interface {
	kill()
	close()
	cpuTime() time.Duration
	memory() int64
}

type groupLimits struct{ pid int }

func applyLimits(p *os.Process, memoryMB int, cpus float64) (procLimits, error) {
	return &groupLimits{pid: p.Pid}, nil
}

func (g *groupLimits) kill()  { _ = syscall.Kill(-g.pid, syscall.SIGKILL) }
func (g *groupLimits) close() {}

// cpuTime and memory only look at the main process, which is enough for tests.
func (g *groupLimits) cpuTime() time.Duration {
	raw, err := os.ReadFile("/proc/" + strconv.Itoa(g.pid) + "/stat")
	if err != nil {
		return 0
	}
	s := string(raw)
	if i := strings.LastIndexByte(s, ')'); i >= 0 {
		s = s[i+1:]
	}
	f := strings.Fields(s)
	if len(f) < 13 {
		return 0
	}
	utime, _ := strconv.ParseInt(f[11], 10, 64)
	stime, _ := strconv.ParseInt(f[12], 10, 64)
	return time.Duration(utime+stime) * 10 * time.Millisecond
}

func (g *groupLimits) memory() int64 {
	raw, err := os.ReadFile("/proc/" + strconv.Itoa(g.pid) + "/statm")
	if err != nil {
		return 0
	}
	f := strings.Fields(string(raw))
	if len(f) < 2 {
		return 0
	}
	pages, _ := strconv.ParseInt(f[1], 10, 64)
	return pages * int64(os.Getpagesize())
}
