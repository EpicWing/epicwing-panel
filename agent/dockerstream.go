package main

import (
	"context"
	"io"
	"os"
	"os/exec"
)

// dockerStream starts a docker command whose output arrives over time (logs,
// events). The caller reads until EOF, then calls wait. On a process node the
// engine answers instead of Docker.
func dockerStream(ctx context.Context, args ...string) (io.ReadCloser, func(), error) {
	if engine != nil {
		pr, pw := io.Pipe()
		ctx, cancel := context.WithCancel(ctx)
		done := make(chan struct{})
		go func() {
			defer close(done)
			pw.CloseWithError(engine.stream(ctx, args, pw))
		}()
		return pr, func() { cancel(); pr.Close(); <-done }, nil
	}
	cmd := exec.CommandContext(ctx, "docker", args...)
	pr, pw, err := os.Pipe()
	if err != nil {
		return nil, nil, err
	}
	cmd.Stdout, cmd.Stderr = pw, pw
	if err := cmd.Start(); err != nil {
		pw.Close()
		pr.Close()
		return nil, nil, err
	}
	pw.Close()
	return pr, func() {
		if cmd.ProcessState == nil {
			_ = cmd.Process.Kill()
		}
		_ = cmd.Wait()
	}, nil
}
