# Deploying vLLM production-stack on Azure AKS

This guide walks you through the script that sets up a vLLM production-stack on top of AKS on Azure. It includes creating an Azure resource group, an AKS cluster and deploying a production AI inference stack using Helm.

## Installing Prerequisites

Before running this setup, ensure you have:

- [Azure CLI](https://learn.microsoft.com/en-us/cli/azure/install-azure-cli)
- [Kubectl](https://kubernetes.io/docs/tasks/tools/#kubectl)
- [Helm](https://helm.sh/docs/intro/install/)

## TL;DR

### Set up

> [!CAUTION]
> This script requires cloud resources and will incur costs. Please make sure all resources are shut down properly.

To run the service, go to the [deployment_on_cloud/azure/](deployment_on_cloud/azure/) folder and run the following command:

```bash
cd deployment_on_cloud/azure/
./entry_point.sh setup
```

### Clean up

To clean up the service, run the following command:

```bash
./entry_point.sh cleanup
```

## Step by Step Explanation

### Step 1: Deploy Azure AKS Cluster

#### 1.1: Define Variables

```bash
AZURE_RESOURCE_GROUP="${AZURE_RESOURCE_GROUP:-production-stack}"
AZURE_REGION="${AZURE_REGION:-southcentralus}"
CLUSTER_NAME="${CLUSTER_NAME:-production-stack}"
USER_NAME="${USER_NAME:-azureuser}"
GPU_NODE_POOL_NAME="${GPU_NODE_POOL_NAME:-gpunodes}"
GPU_NODE_COUNT="${GPU_NODE_COUNT:-1}"
GPU_VM_SIZE="${GPU_VM_SIZE:-Standard_NC48ads_A100_v4}"
```

- `AZURE_RESOURCE_GROUP`: The name of the Azure resource group. The default value is `production-stack`.
- `AZURE_REGION`: The Azure location or region where the AKS cluster will be deployed. The default value is `southcentralus`.
- `CLUSTER_NAME`: The name of the AKS cluster. The default value is `production-stack`.
- `USER_NAME`: The username for the AKS cluster. The default value is `azureuser`.
- `GPU_NODE_POOL_NAME`: The name of the GPU node pool. The default value is `gpunodes`.
- `GPU_NODE_COUNT`: The number of GPU nodes in the GPU node pool. The default value is `1`.
- `GPU_VM_SIZE`: The SKU of the GPU VMs in the GPU node pool. The default value is `Standard_NC48ads_A100_v4`. You can find more GPU VM sizes [here](https://learn.microsoft.com/en-us/azure/virtual-machines/sizes/overview#gpu-accelerated).

#### 1.2: Create Resource Group

```bash
az group create \
    --name "${AZURE_RESOURCE_GROUP}" \
    --location "${AZURE_REGION}"
```

This command creates an Azure resource group. Azure resource group is like a Kubernetes namespace that holds related resources. To clean up all resources, you can simply delete the resource group.

#### 1.3: Create AKS Cluster

```bash
az aks create \
    --resource-group "${AZURE_RESOURCE_GROUP}" \
    --name "${CLUSTER_NAME}" \
    --enable-oidc-issuer \
    --enable-workload-identity \
    --enable-managed-identity \
    --node-count 1 \
    --location "${AZURE_REGION}" \
    --admin-username "${USER_NAME}" \
    --generate-ssh-keys \
    --os-sku Ubuntu
```

This command creates an AKS cluster.

#### 1.4: Download the Kubeconfig file for the AKS cluster

```bash
az aks get-credentials \
    --resource-group "${AZURE_RESOURCE_GROUP}" \
    --name "${CLUSTER_NAME}" \
    --overwrite-existing
```

This command downloads the kubeconfig file for the AKS cluster. The file is stored in `~/.kube/config`.

### Step 2: Add GPUs

#### 2.1: Add GPU Node Pool

```bash
az aks nodepool add \
    --name "${GPU_NODE_POOL_NAME}" \
    --resource-group "${AZURE_RESOURCE_GROUP}" \
    --cluster-name "${CLUSTER_NAME}" \
    --node-count "${GPU_NODE_COUNT}" \
    --node-vm-size "${GPU_VM_SIZE}"
```

This command adds specified number of GPU nodes to the AKS cluster.

#### 2.2: Deploy NVIDIA Device Plugin

```bash
kubectl apply -f "${SCRIPT_DIR}/nvidia-device-plugin-ds.yaml"
```

This command deploys the NVIDIA device plugin to the AKS cluster. The NVIDIA device plugin allows Kubernetes to access the GPUs on the nodes.

### Step 2.3: (Recommended) Configure Azure Files Premium SSD v2 (NFS 4.1) for Shared Model Storage

To avoid re-downloading large model weights on every GPU pod startup or scale-out event, store model weights once on an **Azure Files SSD Provisioned v2 (`PremiumV2_LRS`, NFS 4.1)** share and mount it as a `ReadWriteMany` (RWX) PVC across all vLLM replicas. AKS includes the `file.csi.azure.com` CSI driver by default.

```mermaid
flowchart TD
    accTitle: Shared model storage for two vLLM replicas on AKS
    accDescr: A download Job writes the model once to Azure Files. Both replicas read the same weights and can optionally share a writable compile cache on the same NFS share.
    hub["Hugging Face Hub"] -->|Download once| job["AKS Job: download-qwen25-32b"]
    job -->|Write to /models| share[("Azure Files SSD · NFS 4.1<br/>RWX PVC: vllm-model-store")]
    share -->|Read-only /models| a["vLLM replica 1 · 1 GPU"]
    share -->|Read-only /models| b["vLLM replica 2 · 1 GPU"]
    share -.- cache["Optional writable subPath<br/>vllm-compile-cache"]
    cache -.- a
    cache -.- b
```

Both replicas load `/models/Qwen2.5-32B-Instruct` from the same share. The dashed lines show the optional read-write mount at `/cache/vllm`. Only that mount needs write access in the serving pods.

#### 1. Create an NFS 4.1 StorageClass (Provisioned v2)

Save the following as `azurefiles-nfs-sc.yaml` and apply it:

```yaml
apiVersion: storage.k8s.io/v1
kind: StorageClass
metadata:
  name: azurefiles-ai-nfs-v2
provisioner: file.csi.azure.com
parameters:
  skuName: PremiumV2_LRS
  protocol: nfs
  provisionedBandwidth: "5120"   # Independent throughput in MiB/s (up to 10,340 MiB/s)
  provisionedIops: "20000"       # Independent IOPS (up to 102,400 IOPS)
reclaimPolicy: Retain
volumeBindingMode: Immediate
allowVolumeExpansion: true
mountOptions:
  - nconnect=8
  - noatime
  - rsize=1048576
  - wsize=1048576
```

```bash
kubectl apply -f azurefiles-nfs-sc.yaml
```

> **Sizing tip:** Provisioned v2 (`PremiumV2_LRS` / `PremiumV2_ZRS`) lets you scale read throughput independently of capacity, up to **5× the recommended throughput** for your provisioned size (for example, a **4 TiB** share supports up to **2,548 MiB/s**, and a **10 TiB** share supports up to **5,625 MiB/s**). If using legacy Provisioned v1 (`Premium_LRS`), throughput scales directly with capacity (start at **10 TiB** for **1,125 MiB/s** and **13,240 IOPS**).

#### 2. Create a Shared RWX PVC and Pre-Populate the Model Once

```yaml
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: vllm-model-store
spec:
  accessModes:
    - ReadWriteMany
  storageClassName: azurefiles-ai-nfs-v2
  resources:
    requests:
      storage: 10Ti
```

Run a one-time CPU `Job` on the system node pool to download model weights once into `/models` (so GPU nodes never sit idle downloading weights):

```yaml
apiVersion: batch/v1
kind: Job
metadata:
  name: download-qwen25-32b
spec:
  template:
    spec:
      nodeSelector:
        kubernetes.azure.com/mode: system
      restartPolicy: Never
      containers:
        - name: hf-downloader
          image: python:3.11-slim
          command: ["/bin/sh", "-c"]
          args:
            - |
              set -e
              pip install -q huggingface_hub
              python -c "from huggingface_hub import snapshot_download; snapshot_download('Qwen/Qwen2.5-32B-Instruct', local_dir='/models/Qwen2.5-32B-Instruct', max_workers=16)"
          volumeMounts:
            - name: model-store
              mountPath: /models
      volumes:
        - name: model-store
          persistentVolumeClaim:
            claimName: vllm-model-store
```

#### 3. Reference the Shared PVC in Your Helm Values

Mount `vllm-model-store` read-only for weights and optionally mount a separate read-write `subPath` for `VLLM_CACHE_ROOT` / `TORCHINDUCTOR_CACHE_DIR` to share `torch.compile` caches across replicas. vLLM automatically detects `NFS4` and enables multi-threaded safetensors prefetching when weights fit in host RAM:

```yaml
servingEngineSpec:
  modelSpec:
    - name: "qwen25-32b"
      repository: "vllm/vllm-openai"
      tag: "latest"
      modelURL: "/models/Qwen2.5-32B-Instruct"
      replicaCount: 2
      requestCPU: 8
      requestMemory: "96Gi"
      requestGPU: 1
      vllmConfig:
        extraArgs:
          - "--served-model-name"
          - "Qwen/Qwen2.5-32B-Instruct"
          - "--safetensors-prefetch-num-threads"
          - "16"
      env:
        - name: VLLM_CACHE_ROOT
          value: "/cache/vllm"
        - name: TORCHINDUCTOR_CACHE_DIR
          value: "/cache/vllm/inductor"
      extraVolumes:
        - name: shared-model-store
          persistentVolumeClaim:
            claimName: vllm-model-store
      extraVolumeMounts:
        - name: shared-model-store
          mountPath: /models
          readOnly: true
        - name: shared-model-store
          mountPath: /cache/vllm
          subPath: vllm-compile-cache
```

### Step 3: Deploy the Application Using Helm

After the cluster is created, the next step is to deploy the vLLM application using Helm. The following commands enable the vllm-stack Helm repository.

```bash
helm repo add vllm https://vllm-project.github.io/production-stack
helm repo update
```

This command installs the vLLM stack using the specified YAML configuration file, which contains the settings for the deployment.

```bash
helm upgrade -i --wait \
    vllm vllm/vllm-stack -f "$SETUP_YAML"
```

### Step 4: Clean Up

Cleaning up the resources is as simple as deleting the resource group.

```bash
az group delete \
    --name "${AZURE_RESOURCE_GROUP}" \
    --yes \
    --no-wait
```

## Conclusion

This tutorial covered:

✅ Creating an AKS cluster for vLLM deployment.

✅ Deploying the vLLM application using Helm.

✅ Cleaning up resources after deployment.

Now your Azure AKS production stack is ready for large-scale AI model deployment! 🚀
