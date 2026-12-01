package controller

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strconv"
	"strings"
	"testing"

	corev1 "k8s.io/api/core/v1"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/runtime"
	"sigs.k8s.io/controller-runtime/pkg/client/fake"

	productionstackv1alpha1 "production-stack/api/v1alpha1"
)

func TestDiscoverAdapterAzureBlob(t *testing.T) {
	scheme := runtime.NewScheme()
	if err := corev1.AddToScheme(scheme); err != nil {
		t.Fatalf("failed to add corev1 scheme: %v", err)
	}
	if err := productionstackv1alpha1.AddToScheme(scheme); err != nil {
		t.Fatalf("failed to add v1alpha1 scheme: %v", err)
	}

	var received map[string]string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost || r.URL.Path != "/model/download" {
			t.Errorf("unexpected request: %s %s", r.Method, r.URL.Path)
			w.WriteHeader(http.StatusNotFound)
			return
		}
		if err := json.NewDecoder(r.Body).Decode(&received); err != nil {
			t.Errorf("failed to decode payload: %v", err)
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]string{
			"message": "ok",
			"path":    "/data/lora-adapters/sql-adapter",
		})
	}))
	defer srv.Close()

	parsedURL, err := url.Parse(srv.URL)
	if err != nil {
		t.Fatalf("parse server url: %v", err)
	}
	port, err := strconv.Atoi(parsedURL.Port())
	if err != nil {
		t.Fatalf("parse port: %v", err)
	}

	pod := &corev1.Pod{
		ObjectMeta: metav1.ObjectMeta{Name: "vllm-pod-0", Namespace: "default"},
		Status:     corev1.PodStatus{PodIP: parsedURL.Hostname()},
	}
	repo := "az://vllm-models/loras/sql-adapter"
	adapter := &productionstackv1alpha1.LoraAdapter{
		ObjectMeta: metav1.ObjectMeta{Name: "sql-adapter", Namespace: "default"},
		Spec: productionstackv1alpha1.LoraAdapterSpec{
			BaseModel: "llama3",
			AdapterSource: productionstackv1alpha1.AdapterSource{
				Type:        "azure",
				AdapterName: "sql-adapter",
				Repository:  &repo,
			},
		},
	}

	cl := fake.NewClientBuilder().WithScheme(scheme).WithObjects(pod, adapter).Build()
	reconciler := &LoraAdapterReconciler{
		Client:      cl,
		Scheme:      scheme,
		sidecarPort: port,
	}

	path, err := reconciler.discoverAdapter(context.Background(), adapter, "vllm-pod-0", "default")
	if err != nil {
		t.Fatalf("discoverAdapter returned error: %v", err)
	}
	if path != "/data/lora-adapters/sql-adapter" {
		t.Fatalf("unexpected path: %q", path)
	}
	if received["source_type"] != "azure" || received["model_id"] != repo || received["local_dir"] != "sql-adapter" {
		t.Fatalf("unexpected sidecar payload: %+v", received)
	}
	if _, hasToken := received["token"]; hasToken {
		t.Fatalf("expected no token when CredentialsSecretRef is nil, got %+v", received)
	}
}

func TestDiscoverAdapterAzureBlobValidationAndGCS(t *testing.T) {
	reconciler := &LoraAdapterReconciler{}

	badRepo := "https://example.com/not-az"
	_, err := reconciler.discoverAdapter(context.Background(), &productionstackv1alpha1.LoraAdapter{
		Spec: productionstackv1alpha1.LoraAdapterSpec{
			AdapterSource: productionstackv1alpha1.AdapterSource{
				Type:        "azure",
				AdapterName: "bad-adapter",
				Repository:  &badRepo,
			},
		},
	}, "pod", "default")
	if err == nil || !strings.Contains(err.Error(), "must start with az://") {
		t.Fatalf("expected az:// validation error, got %v", err)
	}

	_, err = reconciler.discoverAdapter(context.Background(), &productionstackv1alpha1.LoraAdapter{
		Spec: productionstackv1alpha1.LoraAdapterSpec{
			AdapterSource: productionstackv1alpha1.AdapterSource{
				Type:        "gcs",
				AdapterName: "gcs-adapter",
			},
		},
	}, "pod", "default")
	if err == nil || !strings.Contains(err.Error(), "GCS adapter discovery not implemented yet") {
		t.Fatalf("expected GCS not-implemented error, got %v", err)
	}
}

func TestDiscoverAdapterAzureBlobEmptyPathRejected(t *testing.T) {
	scheme := runtime.NewScheme()
	if err := corev1.AddToScheme(scheme); err != nil {
		t.Fatalf("failed to add corev1 scheme: %v", err)
	}
	if err := productionstackv1alpha1.AddToScheme(scheme); err != nil {
		t.Fatalf("failed to add v1alpha1 scheme: %v", err)
	}

	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]string{"message": "ok"})
	}))
	defer srv.Close()

	parsedURL, err := url.Parse(srv.URL)
	if err != nil {
		t.Fatalf("parse server url: %v", err)
	}
	port, err := strconv.Atoi(parsedURL.Port())
	if err != nil {
		t.Fatalf("parse port: %v", err)
	}

	pod := &corev1.Pod{
		ObjectMeta: metav1.ObjectMeta{Name: "vllm-pod-0", Namespace: "default"},
		Status:     corev1.PodStatus{PodIP: parsedURL.Hostname()},
	}
	repo := "az://vllm-models/loras/sql-adapter"
	adapter := &productionstackv1alpha1.LoraAdapter{
		ObjectMeta: metav1.ObjectMeta{Name: "sql-adapter", Namespace: "default"},
		Spec: productionstackv1alpha1.LoraAdapterSpec{
			BaseModel: "llama3",
			AdapterSource: productionstackv1alpha1.AdapterSource{
				Type:        "azure",
				AdapterName: "sql-adapter",
				Repository:  &repo,
			},
		},
	}

	cl := fake.NewClientBuilder().WithScheme(scheme).WithObjects(pod, adapter).Build()
	reconciler := &LoraAdapterReconciler{
		Client:      cl,
		Scheme:      scheme,
		sidecarPort: port,
	}

	_, err = reconciler.discoverAdapter(context.Background(), adapter, "vllm-pod-0", "default")
	if err == nil || !strings.Contains(err.Error(), "missing non-empty path") {
		t.Fatalf("expected missing path error, got %v", err)
	}
}
