# vLLM Production Stack Tutorials

Start with the introductory sequence if you are new to the stack. For more specialized topics, use the sections below. See the [official documentation](https://docs.vllm.ai/projects/production-stack/en/latest/) for the published guides.

## Getting started

1. [Install Kubernetes Environment](00-install-kubernetes-env.md)
2. [Minimal Helm Installation](01-minimal-helm-installation.md)
3. [Basic vLLM Configuration](02-basic-vllm-config.md)
4. [Load Model from Persistent Volume](03-load-model-from-pv.md)
5. [Launch Multiple Models](04-launch-multiple-model.md)
6. [Offload KV Cache](05-offload-kv-cache.md)

## Kubernetes and hardware alternatives

- [Multi-node Kubernetes](00-a-install-multinode-kubernetes-env.md)
- [Install the KubeRay operator](00-b-install-kuberay-operator.md)
- [Kubernetes with kind](00-c-install-kind-kubernetes-env.md)
- [Minimal Helm installation on AMD GPUs](01-b-minimal-helm-installation-amd.md)
- [Tesla V100 and other legacy GPUs](25-v100-legacy-gpu-deployment.md)

## Model serving and configuration

- [LoRA-enabled installation](09-lora-enabled-installation.md)
- [Secure vLLM serving](11-secure-vllm-serve.md)
- [Tool-enabled installation](13-tool-enabled-installation.md)
- [vLLM V1](14-vllm-v1.md)
- [Whisper transcription API](23-whisper-api-transcription.md)

## Caching, distributed serving and routing

- [Remote shared KV cache](06-remote-shared-kv-cache.md)
- [Pipeline parallelism](15-basic-pipeline-parallel.md)
- [Disaggregated prefill](16-disagg-prefill.md)
- [KV-aware routing](17-kv-aware-routing.md)
- [Prefix-aware routing](18-prefix-aware-routing.md)
- [Semantic Router integration](24-semantic-router-integration.md)
- [Priority routing](26-priority-routing.md)

## Scaling, ingress and observability

- [Horizontal autoscaling](10-horizontal-autoscaling.md)
- [Distributed tracing](12-distributed-tracing.md)
- [Engine sleep and wakeup](19-engine-sleep-wakeup-mode.md)
- [KEDA autoscaling](20-keda-autoscaling.md)
- [Gateway API Inference Extension](21-gateway-inference-extension.md)
- [Gateway API ingress](22-gateway-api-for-ingress.md)

## Benchmarking

- [Multi-round QA on a single GPU](07-benchmark-multi-round-qa-single-gpu.md)
- [Multi-round QA on multiple GPUs](08-benchmark-multi-round-qa-multi-gpu.md)

## Cloud deployments

- [AWS EKS](cloud_deployments/01-AWS-EKS-deployment.md)
- [Google Cloud GKE](cloud_deployments/02-GCP-GKE-deployment.md)
- [Azure AKS](cloud_deployments/03-Azure-AKS-deployment.md)
- [GKE with LMCache local disk offloading](cloud_deployments/04-GCP-GKE-lmcache-local-disk.md)
- [Oracle Cloud OKE](cloud_deployments/05-OCI-OKE-deployment.md)

## Terraform deployments

- [Azure AKS](terraform/aks/README.md)
- [CoreWeave CKS](terraform/coreweave/README.md)
- [AWS EKS](terraform/eks/README.md)
- [Google Cloud GKE](terraform/gke/README.md)
- [Nebius MK8s](terraform/nebius/README.md)

## Feedback and Contributions

See the [contribution guidelines](../CONTRIBUTING.md) for how to report problems or improve these tutorials.
