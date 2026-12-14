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
- `GPU_VM_SIZE`: The SKU of the GPU VMs in the GPU node pool. The default value is `Standard_NC48ads_A100_v4`. You can find more GPU VM sizes in the [Azure GPU VM sizes documentation](https://learn.microsoft.com/en-us/azure/virtual-machines/sizes/overview#gpu-accelerated).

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

#### 2.1: Add an AKS-Managed GPU Node Pool

> Requires Azure CLI **2.85.0 or later**. With `--enable-managed-gpu=true`, AKS automatically installs and manages the NVIDIA GPU driver, Kubernetes device plugin, DCGM metrics exporter, and GPU health signals — no manual `nvidia-device-plugin` DaemonSet is needed. See [AKS-managed GPU node pools](https://learn.microsoft.com/en-us/azure/aks/aks-managed-gpu-nodes?tabs=add-ubuntu-gpu-node-pool).

```bash
az aks nodepool add \
    --name "${GPU_NODE_POOL_NAME}" \
    --resource-group "${AZURE_RESOURCE_GROUP}" \
    --cluster-name "${CLUSTER_NAME}" \
    --node-count "${GPU_NODE_COUNT}" \
    --node-vm-size "${GPU_VM_SIZE}" \
    --enable-managed-gpu=true
```

Verify the GPU node advertises `nvidia.com/gpu`:

```bash
kubectl get nodes -o custom-columns="NAME:.metadata.name,GPUS:.status.allocatable.nvidia\.com/gpu,DCGM:.metadata.labels.kubernetes\.azure\.com/dcgm-exporter"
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

### Step 3.5 (Optional): Use Azure Container Registry (ACR) and Azure Blob Storage

#### Pulling images from Azure Container Registry

Either attach an existing ACR during cluster creation by setting `ACR_NAME=myregistry` before running `./entry_point.sh setup` (which passes `--attach-acr`), or authenticate with an ACR scoped pull token stored in a Kubernetes `docker-registry` secret and referenced via `servingEngineSpec.modelSpec[].imagePullSecret`:

```bash
kubectl create secret docker-registry acr-pull-secret \
    --docker-server="myregistry.azurecr.io" \
    --docker-username="my-acr-pull-token" \
    --docker-password="my-acr-pull-password"
```

#### Loading models from Azure Blob Storage

With `ENABLE_BLOB_CSI=true` (enabled by default in `entry_point.sh`), the cluster supports Azure Blob CSI volumes (`blob.csi.azure.com`). Alternatively, stream safetensors directly from Azure Blob Storage using vLLM's Run:ai Model Streamer (`az://<container>/<model-path>`):

```yaml
servingEngineSpec:
  runtimeClassName: ""
  modelSpec:
  - name: "opt125m"
    repository: "<myregistry>.azurecr.io/vllm/vllm-openai"
    tag: "latest"
    imagePullSecret: "acr-pull-secret"
    modelURL: "az://<container>/<model-path>"
    replicaCount: 1
    requestCPU: 4
    requestMemory: "16Gi"
    requestGPU: 1
    vllmConfig:
      extraArgs:
        - "--load-format"
        - "runai_streamer"
    env:
      - name: AZURE_STORAGE_ACCOUNT_NAME
        value: "<storage-account-name>"

routerSpec:
  repository: "<myregistry>.azurecr.io/lmcache/lmstack-router"
  tag: "latest"
  imagePullSecrets:
    - name: acr-pull-secret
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
