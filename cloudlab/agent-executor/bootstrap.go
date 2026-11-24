// Copyright 2026 The colocation contributors
// Licensed under the Apache License, Version 2.0.
// Existing-cluster adapter around AX v0.4.0-rc.1's reference Substrate bootstrap.
package main

import (
	"bytes"
	"context"
	"io"
	"log"
	"os"
	"strconv"
	"strings"
	"time"

	"github.com/google/ax/internal/install/executil"
	"github.com/google/ax/internal/install/substrate"
	"gopkg.in/yaml.v3"
)

type cloudRunner struct{ executil.OSRunner }

// Adapt only generated Kubernetes apply input. SQL/stdin for exec is untouched.
func (r cloudRunner) Run(ctx context.Context, s executil.Spec) (executil.Result, error) {
	apply := false
	for _, arg := range s.Args {
		if arg == "apply" {
			apply = true
		}
	}
	if apply && s.Stdin != nil {
		raw, err := io.ReadAll(s.Stdin)
		if err != nil {
			return executil.Result{}, err
		}
		patched, err := renderApply(raw)
		if err != nil {
			return executil.Result{}, err
		}
		s.Stdin = bytes.NewReader(patched)
	}
	return r.OSRunner.Run(ctx, s)
}

func renderApply(raw []byte) ([]byte, error) {
	dec := yaml.NewDecoder(bytes.NewReader(raw))
	var out bytes.Buffer
	enc := yaml.NewEncoder(&out)
	for {
		var doc map[string]interface{}
		err := dec.Decode(&doc)
		if err == io.EOF {
			break
		}
		if err != nil {
			return nil, err
		}
		// Upstream multi-document bundles include empty/comment-only documents.
		if len(doc) == 0 {
			continue
		}
		adapt(doc)
		if err = enc.Encode(doc); err != nil {
			return nil, err
		}
	}
	if err := enc.Close(); err != nil {
		return nil, err
	}
	return out.Bytes(), nil
}

func adapt(doc map[string]interface{}) {
	node := os.Getenv("CLOUDLAB_WORKER_NODE")
	if node == "" {
		node = "node1"
	}
	replaceCredentials(doc)
	if doc["kind"] == "Namespace" {
		meta := doc["metadata"].(map[string]interface{})
		labels, ok := meta["labels"].(map[string]interface{})
		if !ok {
			labels = map[string]interface{}{}
		}
		labels["cloudlab-owner"] = "colocation"
		meta["labels"] = labels
	}
	if doc["kind"] == "WorkerPool" {
		spec := doc["spec"].(map[string]interface{})
		spec["template"] = map[string]interface{}{
			"nodeSelector": map[string]interface{}{"cloudlab-node": node},
			"resources": map[string]interface{}{
				"requests": map[string]interface{}{"cpu": "250m", "memory": "1Gi"},
				"limits":   map[string]interface{}{"cpu": "1", "memory": "1Gi"},
			},
		}
	}
}

func replaceCredentials(value interface{}) {
	switch v := value.(type) {
	case map[string]interface{}:
		key := ""
		switch v["name"] {
		case "AWS_ACCESS_KEY_ID", "RUSTFS_ACCESS_KEY":
			key = "access-key"
		case "AWS_SECRET_ACCESS_KEY", "RUSTFS_SECRET_KEY":
			key = "secret-key"
		}
		if key != "" {
			delete(v, "value")
			v["valueFrom"] = map[string]interface{}{"secretKeyRef": map[string]interface{}{"name": "cloudlab-objectstore", "key": key}}
		}
		if args, ok := v["args"].([]interface{}); ok {
			kept := make([]interface{}, 0, len(args))
			for _, arg := range args {
				text, _ := arg.(string)
				if !strings.HasPrefix(text, "--localhost-registry-replacement=") {
					kept = append(kept, arg)
				}
			}
			v["args"] = kept
		}
		for _, x := range v {
			replaceCredentials(x)
		}
	case []interface{}:
		for _, x := range v {
			replaceCredentials(x)
		}
	}
}

func main() {
	if os.Getenv("CLOUDLAB_BOOTSTRAP_APPROVED") != "yes" {
		log.Fatal("Run through the CloudLab controller after storage/NetworkPolicy verification")
	}
	replicas := 1
	if value := os.Getenv("CLOUDLAB_WORKER_REPLICAS"); value != "" {
		parsed, err := strconv.Atoi(value)
		if err != nil || parsed < 1 || parsed > 4 {
			log.Fatal("Worker replicas must be 1..4")
		}
		replicas = parsed
	}
	err := substrate.Bootstrap(context.Background(), substrate.BootstrapOptions{
		KubeContext: os.Getenv("CLOUDLAB_KUBE_CONTEXT"), AXNamespace: "ax-system", WorkerReplicas: replicas,
		RolloutTimeout: 8 * time.Minute, Runner: cloudRunner{}, Out: os.Stdout,
	})
	if err != nil {
		log.Fatal(err)
	}
}
