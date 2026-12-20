package main

import (
	"context"
	"io/fs"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

const statsInterval = 2 * time.Second

func parsePercent(value string) (float64, bool) {
	value = strings.TrimSpace(strings.TrimSuffix(value, "%"))
	n, err := strconv.ParseFloat(value, 64)
	return n, err == nil
}

func parseBytes(value string) (int64, bool) {
	value = strings.TrimSpace(value)
	if value == "" || value == "-" {
		return 0, false
	}
	// docker stats prints "1.212GiB" without a space before the unit.
	split := strings.IndexFunc(value, func(r rune) bool {
		return (r < '0' || r > '9') && r != '.'
	})
	number, unit := value, ""
	if split >= 0 {
		number, unit = value[:split], strings.TrimSpace(value[split:])
	}
	n, err := strconv.ParseFloat(number, 64)
	if err != nil {
		return 0, false
	}
	multiplier := float64(1)
	switch strings.ToLower(unit) {
	case "kb":
		multiplier = 1000
	case "kib":
		multiplier = 1024
	case "mb":
		multiplier = 1000 * 1000
	case "mib":
		multiplier = 1024 * 1024
	case "gb":
		multiplier = 1000 * 1000 * 1000
	case "gib":
		multiplier = 1024 * 1024 * 1024
	case "tb":
		multiplier = 1000 * 1000 * 1000 * 1000
	case "tib":
		multiplier = 1024 * 1024 * 1024 * 1024
	}
	return int64(n * multiplier), true
}

func parsePair(value string) (int64, int64) {
	parts := strings.SplitN(value, " / ", 2)
	left, _ := parseBytes(parts[0])
	if len(parts) == 1 {
		return left, 0
	}
	right, _ := parseBytes(parts[1])
	return left, right
}

func (c *consoleManager) statsLoop(ctx context.Context, name string) {
	ticker := time.NewTicker(statsInterval)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			c.sampleStats(ctx, name)
		}
	}
}

func (c *consoleManager) statsAllLoop(ctx context.Context) {
	ticker := time.NewTicker(statsInterval)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			names, err := c.containers.ManagedNames(ctx)
			if err != nil || len(names) == 0 {
				continue
			}
			c.sampleMany(ctx, names)
		}
	}
}

func (c *consoleManager) sampleStats(ctx context.Context, name string) {
	c.sampleMany(ctx, []string{name})
}

// containerInfo is what one inspect call tells about a managed container.
type containerInfo struct {
	status    string
	startedAt string
	pid       int
}

// containerUsage is one line of docker stats.
type containerUsage struct {
	cpu                     float64
	memoryUsed, memoryLimit int64
	networkRx, networkTx    int64
}

const inspectStatsFormat = `{{.Name}}|{{index .Config.Labels "` + managedLabel + `"}}|{{.State.Status}}|{{.State.StartedAt}}|{{.State.Pid}}`
const usageStatsFormat = "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}|{{.NetIO}}"

// sampleMany sends one stats frame per container. It needs two docker calls for
// all containers together (inspect and stats), not several per container: every
// docker CLI call costs a process plus work in dockerd, every two seconds.
func (c *consoleManager) sampleMany(ctx context.Context, names []string) {
	infos := inspectContainers(ctx, names)
	var running []string
	for _, name := range names {
		info, ok := infos[name]
		if !ok {
			continue
		}
		if info.status != "running" {
			// Stopped: only the disk size, and only when the cache has expired.
			if c.diskDue(name) {
				c.send(map[string]any{"type": "disk", "name": name, "disk_used_bytes": c.diskUsage(name)})
			}
			continue
		}
		running = append(running, name)
	}
	if len(running) == 0 {
		return
	}
	usage := containerStats(ctx, running)
	for _, name := range running {
		if u, ok := usage[name]; ok {
			c.sendStats(name, infos[name], u)
		}
	}
}

func (c *consoleManager) sendStats(name string, info containerInfo, u containerUsage) {
	frame := map[string]any{
		"type": "stats", "name": name, "cpu_percent": u.cpu,
		"memory_used_bytes": u.memoryUsed, "memory_limit_bytes": u.memoryLimit,
		"disk_used_bytes": c.diskUsage(name), "network_rx_bytes": u.networkRx,
		"network_tx_bytes": u.networkTx, "started_at": info.startedAt,
	}
	// Packet and protocol counters of the container; left out if they cannot be read.
	if counters := readNetOfPid(info.pid); counters != nil {
		frame["net"] = counters
	}
	// Console line counters of the last window, see floodwatch.go.
	c.ensureFloodWatch(name)
	if flood := consoleFlood.snapshot(name); flood != nil {
		frame["console"] = flood
	}
	c.send(frame)
}

// inspectContainers returns status, start time and pid of the managed containers.
// One container that vanished between listing and inspecting makes docker fail the
// whole call, so then each one is asked on its own.
func inspectContainers(ctx context.Context, names []string) map[string]containerInfo {
	out, err := runDocker(ctx, append([]string{"inspect", "--format", inspectStatsFormat}, names...)...)
	if err != nil && len(names) > 1 {
		result := map[string]containerInfo{}
		for _, name := range names {
			for k, v := range inspectContainers(ctx, []string{name}) {
				result[k] = v
			}
		}
		return result
	}
	if err != nil {
		return nil
	}
	return parseInspectStats(out)
}

func parseInspectStats(out string) map[string]containerInfo {
	result := map[string]containerInfo{}
	for _, line := range strings.Split(out, "\n") {
		parts := strings.Split(strings.TrimSpace(line), "|")
		if len(parts) != 5 || parts[1] != "true" {
			continue
		}
		name := strings.TrimPrefix(parts[0], "/")
		if !containerNameRe.MatchString(name) {
			continue
		}
		pid, _ := strconv.Atoi(parts[4])
		result[name] = containerInfo{status: parts[2], startedAt: parts[3], pid: pid}
	}
	return result
}

// containerStats runs one docker stats for all running containers.
func containerStats(ctx context.Context, names []string) map[string]containerUsage {
	out, err := runDocker(ctx, append([]string{"stats", "--no-stream", "--format", usageStatsFormat}, names...)...)
	if err != nil && len(names) > 1 {
		result := map[string]containerUsage{}
		for _, name := range names {
			for k, v := range containerStats(ctx, []string{name}) {
				result[k] = v
			}
		}
		return result
	}
	if err != nil {
		return nil
	}
	return parseUsageStats(out)
}

func parseUsageStats(out string) map[string]containerUsage {
	result := map[string]containerUsage{}
	for _, line := range strings.Split(out, "\n") {
		fields := strings.SplitN(strings.TrimSpace(line), "|", 4)
		if len(fields) != 4 {
			continue
		}
		cpu, ok := parsePercent(fields[1])
		if !ok {
			continue
		}
		var u containerUsage
		u.cpu = cpu
		u.memoryUsed, u.memoryLimit = parsePair(fields[2])
		u.networkRx, u.networkTx = parsePair(fields[3])
		result[strings.TrimPrefix(fields[0], "/")] = u
	}
	return result
}

func (c *consoleManager) measureDisk(name string) int64 {
	path := c.containers.dataPath(name)
	output, err := exec.Command("du", "-sb", path).Output()
	if err != nil {
		// No du (Windows): add up the file sizes.
		return walkSize(path)
	}
	value := strings.Fields(string(output))
	if len(value) == 0 {
		return 0
	}
	bytes, err := strconv.ParseInt(value[0], 10, 64)
	if err != nil {
		return 0
	}
	return bytes
}

func walkSize(path string) int64 {
	var total int64
	_ = filepath.WalkDir(path, func(_ string, d fs.DirEntry, err error) error {
		if err != nil {
			return nil
		}
		if d.Type().IsRegular() {
			if info, err := d.Info(); err == nil {
				total += info.Size()
			}
		}
		return nil
	})
	return total
}
