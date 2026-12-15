package main

import (
	"context"
	"log"
	"path/filepath"
)

// startEngine turns on the process engine when policy.json asks for it.
func startEngine(ctx context.Context) error {
	policy := loadContainerPolicy()
	if policy.Runtime != "process" || engine != nil {
		return nil
	}
	if !validDataDir(policy.DataDir) {
		log.Print("process engine: no valid data_dir, servers cannot run")
		return nil
	}
	base := filepath.Dir(policy.DataDir)
	e, err := newProcEngine(policy.DataDir, filepath.Join(filepath.Dir(configPath()), "servers"), filepath.Join(base, "runtimes"))
	if err != nil {
		return err
	}
	engine = e
	log.Printf("servers run as processes, data in %s", policy.DataDir)
	go e.resume(ctx)
	return nil
}
