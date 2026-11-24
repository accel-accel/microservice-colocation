package main

import (
	"bytes"
	"gopkg.in/yaml.v3"
	"io"
	"strings"
	"testing"
)

func TestCredentialsAndRegistry(t *testing.T) {
	v := map[string]interface{}{"env": []interface{}{map[string]interface{}{"name": "AWS_SECRET_ACCESS_KEY", "value": "upstream-default"}}, "args": []interface{}{"--keep=true", "--localhost-registry-replacement=kind-registry:5000"}}
	replaceCredentials(v)
	env := v["env"].([]interface{})[0].(map[string]interface{})
	if _, ok := env["value"]; ok {
		t.Fatal("literal credential retained")
	}
	if env["valueFrom"] == nil {
		t.Fatal("secret ref missing")
	}
	if len(v["args"].([]interface{})) != 1 {
		t.Fatal("local kind registry still configured")
	}
}
func TestWorkerNodeAndResources(t *testing.T) {
	v := map[string]interface{}{"kind": "WorkerPool", "spec": map[string]interface{}{"replicas": 1}}
	adapt(v)
	tmpl := v["spec"].(map[string]interface{})["template"].(map[string]interface{})
	if tmpl["nodeSelector"].(map[string]interface{})["cloudlab-node"] != "node1" {
		t.Fatal("worker not pinned to node1")
	}
	if tmpl["resources"] == nil {
		t.Fatal("worker resources missing")
	}
}

func TestSkipEmptyApplyDocuments(t *testing.T) {
	raw := []byte("---\n# comment\n---\napiVersion: v1\nkind: Namespace\nmetadata:\n  name: ate-system\n---\n")
	result, err := renderApply(raw)
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(result), "null") {
		t.Fatal("empty document emitted")
	}
	dec := yaml.NewDecoder(bytes.NewReader(result))
	count := 0
	for {
		var doc map[string]interface{}
		err = dec.Decode(&doc)
		if err == io.EOF {
			break
		}
		if err != nil {
			t.Fatal(err)
		}
		if doc["apiVersion"] == nil || doc["kind"] == nil {
			t.Fatal("invalid resource")
		}
		count++
	}
	if count != 1 {
		t.Fatalf("got %d resources", count)
	}
}
