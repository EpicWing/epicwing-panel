package main

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"log"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

const (
	managedLabel   = "epicwing.managed"
	dockerTimeout  = 60 * time.Second
	installTimeout = 30 * time.Minute
	// pullTimeout is for pulling a missing image before docker create. Images of game
	// servers are often more than a gigabyte, far beyond dockerTimeout.
	pullTimeout   = 30 * time.Minute
	stopGraceSecs = 30
	containerHome = "/home/container"
	installerRoot = "/mnt/server"
)

var (
	containerNameRe   = regexp.MustCompile(`^[a-z0-9][a-z0-9_.-]{0,62}$`)
	shellEntrypointRe = regexp.MustCompile(`^[A-Za-z0-9_./-]+$`)
	envKeyRe          = regexp.MustCompile(`^[A-Za-z_][A-Za-z0-9_]{0,127}$`)
	errNotManaged     = errors.New("container is not managed by epicwing")
)

type PortMapping struct {
	Host      int    `json:"host"`
	Container int    `json:"container"`
	Proto     string `json:"proto"`
	IP        string `json:"ip"`
}

// ContainerSpec describes a container. MemoryMB and CPUs of 0 mean unlimited.
// Data mounts <policy data dir>/<name> at /home/container and runs the container
// as the agent's own user, so the files stay writable without root.
type ContainerSpec struct {
	Name     string            `json:"name"`
	Image    string            `json:"image"`
	Ports    []PortMapping     `json:"ports"`
	Env      map[string]string `json:"env"`
	MemoryMB int               `json:"memory_mb"`
	CPUs     float64           `json:"cpus"`
	Data     bool              `json:"data"`
	// Web marks a web server: no published ports, reachable only through the node's
	// proxy over its own internal network.
	Web bool `json:"web"`
}

type InstallSpec struct {
	Name                string            `json:"name"`
	Image               string            `json:"image"`
	InstallerImage      string            `json:"installer_image"`
	InstallerEntrypoint string            `json:"installer_entrypoint"`
	Env                 map[string]string `json:"env"`
	MemoryMB            int               `json:"memory_mb"`
	CPUs                float64           `json:"cpus"`
	InstallScript       string            `json:"install_script"`
}

// ContainerPolicy is set per node: which images may run and which host ports may be used.
type ContainerPolicy struct {
	AllowedImages []string
	PortMin       int
	PortMax       int
	ImageCaps     map[string][]string
	ImageDigests  map[string]string
	BindIP        string
	DataDir       string
	Web           WebPolicy
	Runtime       string
}

type dockerRunner func(ctx context.Context, args ...string) (string, error)

type containerManager struct {
	policy   ContainerPolicy
	run      dockerRunner
	mkdir    func(path string, perm os.FileMode) error
	uid, gid int
	// inputWriter, stopPoll and stopWait are only set in tests; zero values mean the defaults.
	inputWriter func(ctx context.Context, name, line string) error
	stopPoll    time.Duration
	stopWait    time.Duration
	// portProbe is only set in tests; nil means probePort.
	portProbe portProbe
	// network is the server network once it is known to exist. Installs run next to
	// other commands, so it is only used through netMu.
	netMu   sync.Mutex
	network string
	// ensureNet creates the server network when it is missing; nil means it cannot.
	ensureNet func(ctx context.Context) (string, error)
	// pull runs docker pull with pullTimeout; nil means run (tests).
	pull dockerRunner
}

func newContainerManager(policy ContainerPolicy) *containerManager {
	return &containerManager{
		policy:  policy,
		run:     runDocker,
		mkdir:   os.MkdirAll,
		uid:     os.Getuid(),
		gid:     os.Getgid(),
		network: currentServerNetwork(),
		pull: func(ctx context.Context, args ...string) (string, error) {
			return runDockerTimeout(ctx, pullTimeout, args...)
		},
		ensureNet: func(ctx context.Context) (string, error) {
			if err := ensureServerNetwork(ctx, runDocker); err != nil {
				return "", err
			}
			return currentServerNetwork(), nil
		},
	}
}

func (m *containerManager) networkName() string {
	m.netMu.Lock()
	defer m.netMu.Unlock()
	return m.network
}

// serverNet returns the server network and tries to create it when it is missing.
// Containers are never created or started without it, so nothing ends up in the
// default bridge where containers can reach each other.
func (m *containerManager) serverNet(ctx context.Context) (string, error) {
	m.netMu.Lock()
	defer m.netMu.Unlock()
	if m.network != "" {
		return m.network, nil
	}
	if m.ensureNet != nil {
		name, err := m.ensureNet(ctx)
		if err == nil && name != "" {
			m.network = name
			return name, nil
		}
		if err != nil {
			log.Printf("server network: %v", err)
		}
	}
	return "", &agentError{
		Code: codeNetworkMissing,
		Msg:  "the server network " + serverNetworkName + " is missing, servers do not start without it",
	}
}

func runDocker(ctx context.Context, args ...string) (string, error) {
	return runDockerTimeout(ctx, dockerTimeout, args...)
}

func runDockerTimeout(ctx context.Context, timeout time.Duration, args ...string) (string, error) {
	ctx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()
	if engine != nil {
		return engine.run(ctx, args...)
	}
	var out, errOut bytes.Buffer
	cmd := exec.CommandContext(ctx, "docker", args...)
	cmd.Stdout = &out
	cmd.Stderr = &errOut
	if err := cmd.Run(); err != nil {
		return "", fmt.Errorf("docker %s: %w: %s", args[0], err, strings.TrimSpace(errOut.String()))
	}
	return strings.TrimSpace(out.String()), nil
}

func (m *containerManager) validateInstall(spec InstallSpec) error {
	if !containerNameRe.MatchString(spec.Name) {
		return errors.New("invalid container name")
	}
	if !imageAllowed(m.policy.AllowedImages, spec.Image) {
		// Hint for the operator: the image must be allowed in the node's policy.json
		return fmt.Errorf("image %q is not on the allowlist; add it to allowed_images in policy.json on this node", spec.Image)
	}
	if !imageAllowed(m.policy.AllowedImages, spec.InstallerImage) {
		// Hint for the operator: the installer image must be allowed in policy.json as well
		return fmt.Errorf("installer image %q is not on the allowlist; add it to allowed_images in policy.json on this node", spec.InstallerImage)
	}
	if spec.InstallerEntrypoint == "" || !shellEntrypointRe.MatchString(spec.InstallerEntrypoint) {
		return errors.New("invalid installer entrypoint")
	}
	if len(spec.InstallScript) == 0 || len(spec.InstallScript) > 65535 || strings.ContainsRune(spec.InstallScript, '\x00') {
		return errors.New("invalid install script")
	}
	if spec.MemoryMB != 0 && (spec.MemoryMB < 16 || spec.MemoryMB > 65536) {
		return errors.New("memory limit must be 0 or between 16 and 65536 MB")
	}
	if spec.CPUs != 0 && (spec.CPUs < 0.1 || spec.CPUs > 64) {
		return errors.New("cpu limit must be 0 or between 0.1 and 64")
	}
	if !validDataDir(m.policy.DataDir) {
		return errors.New("the policy has no valid data_dir")
	}
	return nil
}

// Install runs an egg script in a short-lived installer container against the
// server's data directory. The server container itself stays stopped.
func (m *containerManager) Install(ctx context.Context, spec InstallSpec) (string, error) {
	if err := m.validateInstall(spec); err != nil {
		return "", err
	}
	if _, err := m.serverNet(ctx); err != nil {
		return "", err
	}
	if err := m.mkdir(m.dataPath(spec.Name), 0o750); err != nil {
		return "", fmt.Errorf("creating the data directory: %w", err)
	}
	args := m.installArgs(spec)

	ctx, cancel := context.WithTimeout(ctx, installTimeout)
	defer cancel()
	var out, errOut bytes.Buffer
	var runErr error
	if engine != nil {
		runErr = engine.install(ctx, spec, &out, &errOut)
	} else {
		cmd := exec.CommandContext(ctx, "docker", args...)
		cmd.Stdin = strings.NewReader(spec.InstallScript)
		cmd.Stdout = &out
		cmd.Stderr = &errOut
		runErr = cmd.Run()
	}
	if err := runErr; err != nil {
		logs := strings.TrimSpace(out.String() + "\n" + errOut.String())
		if len(logs) > 4000 {
			logs = logs[len(logs)-4000:]
		}
		return logs, fmt.Errorf("install failed: %w: %s", err, logs)
	}
	return strings.TrimSpace(out.String()), nil
}

// installWrapper runs the egg install script, then gives the installed files to the
// runtime user. $0 is the shell, $1 the script path, $2 the owner (uid:gid) and $3
// the target directory. The exit status of the script is kept. If chown fails, the
// install counts as failed, so the server never starts with files it cannot write.
const installWrapper = `cat > /tmp/epicwing-install.sh || exit 1; "$0" "$1"; rc=$?; chown -R "$2" "$3" || { [ "$rc" -eq 0 ] && rc=1; }; exit "$rc"`

func (m *containerManager) installArgs(spec InstallSpec) []string {
	args := []string{
		"run", "--rm", "--name", spec.Name + "-install",
		"--cap-drop", "ALL", "--security-opt", "no-new-privileges",
		"--cap-add", "CHOWN", "--cap-add", "DAC_OVERRIDE", "--cap-add", "FOWNER",
		"--pids-limit", "512", "--interactive",
		"--mount", "type=bind,src=" + m.dataPath(spec.Name) + ",dst=" + containerHome,
		// Eggs from Pterodactyl write to /mnt/server, EpicWing uses /home/container.
		// Mount the same server directory at both paths.
		"--mount", "type=bind,src=" + m.dataPath(spec.Name) + ",dst=" + installerRoot,
		"--workdir", containerHome,
		"--entrypoint", spec.InstallerEntrypoint,
	}
	if network := m.networkName(); network != "" {
		args = append(args, "--network", network)
	}
	if spec.MemoryMB > 0 {
		args = append(args, "--memory", strconv.Itoa(spec.MemoryMB)+"m", "--memory-swap", strconv.Itoa(spec.MemoryMB)+"m")
	}
	if spec.CPUs > 0 {
		args = append(args, "--cpus", strconv.FormatFloat(spec.CPUs, 'f', -1, 64))
	}
	keys := make([]string, 0, len(spec.Env))
	for k := range spec.Env {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	for _, k := range keys {
		args = append(args, "--env", k+"="+spec.Env[k])
	}
	// Use the shell of the installer image. Imported eggs often use Bash syntax,
	// and /bin/sh is dash in the Debian image.
	args = append(args,
		m.pinned(spec.InstallerImage),
		"-c", installWrapper,
		spec.InstallerEntrypoint,
		"/tmp/epicwing-install.sh",
		fmt.Sprintf("%d:%d", m.uid, m.gid),
		installerRoot,
	)

	return args
}

// validDataDir accepts a clean absolute path without characters that would break
// the --mount option.
func validDataDir(dir string) bool {
	return filepath.IsAbs(dir) && filepath.Clean(dir) == dir && dir != "/" &&
		!strings.ContainsAny(dir, ",\r\n\x00")
}

func (m *containerManager) dataPath(name string) string {
	return filepath.Join(m.policy.DataDir, name)
}

func (m *containerManager) validate(spec ContainerSpec) error {
	if !containerNameRe.MatchString(spec.Name) {
		return errors.New("invalid container name")
	}
	if !imageAllowed(m.policy.AllowedImages, spec.Image) {
		// Hint for the operator: the image must be allowed in the node's policy.json
		return fmt.Errorf("image %q is not on the allowlist; add it to allowed_images in policy.json on this node", spec.Image)
	}
	if len(spec.Ports) > 32 {
		return errors.New("too many ports")
	}
	for _, p := range spec.Ports {
		if p.Host < m.policy.PortMin || p.Host > m.policy.PortMax {
			return fmt.Errorf("host port %d is outside the node's port range", p.Host)
		}
		if err := m.checkPortIP(p.IP); err != nil {
			return err
		}
		if p.Container < 1 || p.Container > 65535 {
			return fmt.Errorf("invalid container port %d", p.Container)
		}
		if p.Proto != "tcp" && p.Proto != "udp" {
			return fmt.Errorf("invalid protocol %q", p.Proto)
		}
	}
	if len(spec.Env) > 64 {
		return errors.New("too many environment variables")
	}
	for k, v := range spec.Env {
		if !envKeyRe.MatchString(k) {
			return fmt.Errorf("invalid environment variable name %q", k)
		}
		if strings.ContainsAny(v, "\x00\r\n") || len(v) > 4096 {
			return fmt.Errorf("invalid value for %s", k)
		}
	}
	if spec.MemoryMB != 0 && (spec.MemoryMB < 16 || spec.MemoryMB > 65536) {
		return errors.New("memory limit must be 0 (unlimited) or between 16 and 65536 MB")
	}
	if spec.CPUs != 0 && (spec.CPUs < 0.1 || spec.CPUs > 64) {
		return errors.New("cpu limit must be 0 (unlimited) or between 0.1 and 64")
	}
	if spec.Data && !validDataDir(m.policy.DataDir) {
		return errors.New("the policy has no valid data_dir")
	}
	if spec.Web {
		if !m.policy.Web.Enabled {
			return errors.New("web hosting is not enabled on this node")
		}
		if len(spec.Ports) > 0 {
			return errors.New("web servers must not publish ports, they are reached through the proxy")
		}
	}
	return nil
}

func (m *containerManager) createArgs(spec ContainerSpec) []string {
	args := []string{
		"create",
		"--name", spec.Name,
		"--label", managedLabel + "=true",
		"--cap-drop", "ALL",
		"--security-opt", "no-new-privileges",
		"--pids-limit", "512",
		"--log-opt", "max-size=10m", "--log-opt", "max-file=3",
	}
	if network := m.networkName(); network != "" {
		args = append(args, "--network", network)
	}
	if spec.MemoryMB > 0 {
		args = append(args, "--memory", strconv.Itoa(spec.MemoryMB)+"m", "--memory-swap", strconv.Itoa(spec.MemoryMB)+"m")
	}
	if spec.CPUs > 0 {
		args = append(args, "--cpus", strconv.FormatFloat(spec.CPUs, 'f', -1, 64))
	}
	if spec.Data {
		args = append(args,
			"--user", fmt.Sprintf("%d:%d", m.uid, m.gid),
			"--mount", "type=bind,src="+m.dataPath(spec.Name)+",dst="+containerHome,
			"-w", containerHome,
			"-e", "HOME="+containerHome,
			"--interactive", "--tty",
		)
	}
	for _, c := range m.policy.ImageCaps[spec.Image] {
		args = append(args, "--cap-add", c)
	}
	for _, p := range spec.Ports {
		args = append(args, "-p", fmt.Sprintf("%s:%d:%d/%s", m.portAddr(p), p.Host, p.Container, p.Proto))
	}
	keys := make([]string, 0, len(spec.Env))
	for k := range spec.Env {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	for _, k := range keys {
		args = append(args, "-e", k+"="+spec.Env[k])
	}
	return append(args, m.pinned(spec.Image))
}

// Create validates the spec and creates (does not start) a labelled container. Returns its ID.
func (m *containerManager) Create(ctx context.Context, spec ContainerSpec) (string, error) {
	if err := m.validate(spec); err != nil {
		return "", err
	}
	if _, err := m.serverNet(ctx); err != nil {
		return "", err
	}
	if spec.Data {
		if err := m.mkdir(m.dataPath(spec.Name), 0o750); err != nil {
			return "", fmt.Errorf("creating the data directory: %w", err)
		}
	}
	// Pull first, so docker create never pulls on its own under the short timeout.
	// For a web server this also happens before its network exists.
	if err := m.ensureImage(ctx, m.pinned(spec.Image)); err != nil {
		return "", err
	}
	if engine != nil {
		if spec.Web {
			return "", errors.New("web hosting is not available on this node")
		}
		return engine.create(ctx, spec)
	}
	if spec.Web {
		return m.createWeb(ctx, spec)
	}
	return m.run(ctx, m.createArgs(spec)...)
}

// ensureImage pulls the image (by digest when it is pinned) if it is not on the node
// yet. The pull gets its own long timeout.
func (m *containerManager) ensureImage(ctx context.Context, ref string) error {
	if _, err := m.run(ctx, "image", "inspect", "--format", "{{.Id}}", ref); err == nil {
		return nil
	}
	pull := m.pull
	if pull == nil {
		pull = m.run
	}
	log.Printf("image %s is not on this node, pulling it", ref)
	if _, err := pull(ctx, "pull", "--quiet", ref); err != nil {
		return fmt.Errorf("pulling image %s: %w", ref, err)
	}
	return nil
}

// createWeb creates a web server in the server network (for outgoing traffic) and in
// its own internal network, which only the proxy joins. Whatever this call created is
// removed again when a later step fails.
func (m *containerManager) createWeb(ctx context.Context, spec ContainerSpec) (string, error) {
	network, created, err := m.ensureWebNetwork(ctx, spec.Name)
	if err != nil {
		return "", err
	}
	// The proxy may have joined the new network in the meantime (its watch loop
	// connects every web network), so removeWebNetwork disconnects it first.
	undoNetwork := func() {
		if !created {
			return
		}
		if err := m.removeWebNetwork(ctx, spec.Name); err != nil {
			log.Printf("web server %s: rolling back: %v", spec.Name, err)
		}
	}
	id, err := m.run(ctx, m.createArgs(spec)...)
	if err != nil {
		undoNetwork()
		return "", err
	}
	if _, err := m.run(ctx, "network", "connect", network, spec.Name); err != nil {
		_, _ = m.run(ctx, "rm", "-f", spec.Name)
		undoNetwork()
		return "", fmt.Errorf("connecting %s to %s: %w", spec.Name, network, err)
	}
	// The server itself is fine without the proxy, the next proxy.apply connects it.
	if err := m.connectProxy(ctx, network); err != nil {
		log.Printf("web server %s: connecting the proxy: %v", spec.Name, err)
	}
	return id, nil
}

func (m *containerManager) requireManaged(ctx context.Context, name string) error {
	if !containerNameRe.MatchString(name) {
		return errors.New("invalid container name")
	}
	out, err := m.run(ctx, "inspect", "--format", `{{index .Config.Labels "`+managedLabel+`"}}`, name)
	if err != nil {
		return err
	}
	if out != "true" {
		return errNotManaged
	}
	return nil
}

// Status returns the Docker state (created, running, exited, ...) and the exit code.
func (m *containerManager) Status(ctx context.Context, name string) (string, int, error) {
	if !containerNameRe.MatchString(name) {
		return "", 0, errors.New("invalid container name")
	}
	format := `{{index .Config.Labels "` + managedLabel + `"}}|{{.State.Status}}|{{.State.ExitCode}}`
	out, err := m.run(ctx, "inspect", "--format", format, name)
	if err != nil {
		return "", 0, err
	}
	parts := strings.Split(out, "|")
	if parts[0] != "true" {
		return "", 0, errNotManaged
	}
	if len(parts) != 3 {
		return "", 0, fmt.Errorf("unexpected inspect output %q", out)
	}
	code, _ := strconv.Atoi(parts[2])
	return parts[1], code, nil
}

func (m *containerManager) ManagedNames(ctx context.Context) ([]string, error) {
	out, err := m.run(ctx, "ps", "-a", "--filter", "label="+managedLabel, "--format", "{{.Names}}")
	if err != nil {
		return nil, err
	}
	var names []string
	for _, line := range strings.Split(out, "\n") {
		name := strings.TrimSpace(line)
		if name != "" && containerNameRe.MatchString(name) {
			names = append(names, name)
		}
	}
	sort.Strings(names)
	return names, nil
}

func (m *containerManager) Start(ctx context.Context, name string) error {
	if err := m.requireManaged(ctx, name); err != nil {
		return classifyDockerError(err)
	}
	if _, err := m.serverNet(ctx); err != nil {
		return err
	}
	// Check the host ports first: a busy port is common while a server is moved from
	// another panel, and docker's own error text is not something users should see.
	if err := m.checkPorts(ctx, name); err != nil {
		return err
	}
	_, err := m.run(ctx, "start", name)
	return classifyDockerError(err)
}

const (
	stopFallbackSecs = 10
	defaultStopWait  = 30 * time.Second
	defaultStopPoll  = 500 * time.Millisecond
)

// Stop stops the container with docker stop (SIGTERM, SIGKILL after the grace period).
func (m *containerManager) Stop(ctx context.Context, name string) error {
	return m.StopWithCommand(ctx, name, "")
}

// StopWithCommand sends the egg's stop command into the console and waits for the
// container to exit. If it keeps running or the command cannot be written, it falls
// back to docker stop. Without a usable command it behaves like Stop.
func (m *containerManager) StopWithCommand(ctx context.Context, name, command string) error {
	if err := m.requireManaged(ctx, name); err != nil {
		return err
	}
	grace := stopGraceSecs
	if command != "" {
		if !validConsoleInput(command) {
			log.Printf("invalid stop command for %s, using docker stop", name)
		} else {
			if m.stopViaCommand(ctx, name, command) {
				return nil
			}
			grace = stopFallbackSecs
		}
	}
	_, err := m.run(ctx, "stop", "-t", strconv.Itoa(grace), name)
	return err
}

func (m *containerManager) writeLine(ctx context.Context, name, line string) error {
	if m.inputWriter != nil {
		return m.inputWriter(ctx, name, line)
	}
	if engine != nil {
		return engine.writeStdin(name, line+"\n")
	}
	return attachWrite(ctx, dockerSocket, name, line+"\n")
}

// stopViaCommand reports whether the container is stopped after the command.
func (m *containerManager) stopViaCommand(ctx context.Context, name, command string) bool {
	state, _, err := m.Status(ctx, name)
	if err != nil {
		return false
	}
	if state != "running" {
		return true
	}
	if err := m.writeLine(ctx, name, command); err != nil {
		log.Printf("stop command for %s failed: %v", name, err)
		return false
	}
	wait, poll := m.stopWait, m.stopPoll
	if wait <= 0 {
		wait = defaultStopWait
	}
	if poll <= 0 {
		poll = defaultStopPoll
	}
	begin := time.Now()
	deadline := begin.Add(wait)
	for time.Now().Before(deadline) {
		sleepCtx(ctx, poll)
		if ctx.Err() != nil {
			return false
		}
		state, _, err := m.Status(ctx, name)
		if err != nil {
			return false
		}
		if state != "running" {
			log.Printf("%s stopped via console command in %s", name, time.Since(begin).Round(time.Millisecond))
			return true
		}
	}
	log.Printf("%s did not stop within %s after the stop command, falling back to docker stop", name, wait)
	return false
}

func (m *containerManager) Kill(ctx context.Context, name string) error {
	if err := m.requireManaged(ctx, name); err != nil {
		return err
	}
	_, err := m.run(ctx, "kill", name)
	return err
}

// Remove deletes the container and, for a web server, its internal network. The
// network is also cleaned up when the container is already gone.
func (m *containerManager) Remove(ctx context.Context, name string) error {
	if err := m.requireManaged(ctx, name); err != nil {
		if errorCode(classifyDockerError(err)) == codeContainerMissing {
			m.cleanupWebNetwork(ctx, name)
		}
		return err
	}
	if _, err := m.run(ctx, "rm", "-f", name); err != nil {
		return err
	}
	m.cleanupWebNetwork(ctx, name)
	return nil
}

// cleanupWebNetwork only logs a failure: the container is gone either way, and a left
// over network is harmless until the next try.
func (m *containerManager) cleanupWebNetwork(ctx context.Context, name string) {
	if err := m.removeWebNetwork(ctx, name); err != nil {
		log.Printf("web server %s: %v", name, err)
	}
}
