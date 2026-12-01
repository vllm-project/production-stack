resource "random_pet" "rg_name" {
  prefix = var.resource_group_name_prefix
}

resource "azurerm_resource_group" "rg" {
  location = var.resource_group_location
  name     = random_pet.rg_name.id
}

resource "random_pet" "azurerm_kubernetes_cluster_name" {
  prefix = "cluster"
}

resource "random_pet" "azurerm_kubernetes_cluster_dns_prefix" {
  prefix = "dns"
}

resource "azurerm_kubernetes_cluster" "k8s" {
  location                  = azurerm_resource_group.rg.location
  name                      = random_pet.azurerm_kubernetes_cluster_name.id
  resource_group_name       = azurerm_resource_group.rg.name
  dns_prefix                = random_pet.azurerm_kubernetes_cluster_dns_prefix.id
  oidc_issuer_enabled       = true
  workload_identity_enabled = true

  identity {
    type = "SystemAssigned"
  }

  storage_profile {
    blob_driver_enabled = var.enable_blob_csi_driver
  }

  default_node_pool {
    name       = "agentpool"
    vm_size    = "standard_d4_v4"
    node_count = var.node_count
  }

  linux_profile {
    admin_username = var.username
    ssh_key {
      key_data = azapi_resource_action.ssh_public_key_gen.output.publicKey
    }
  }
  network_profile {
    network_plugin    = "kubenet"
    load_balancer_sku = "standard"
  }
}

resource "random_string" "storage_suffix" {
  length  = 8
  special = false
  upper   = false
}

resource "azurerm_container_registry" "acr" {
  count               = var.enable_acr ? 1 : 0
  name                = "vllmacr${random_string.storage_suffix.result}"
  resource_group_name = azurerm_resource_group.rg.name
  location            = azurerm_resource_group.rg.location
  sku                 = var.acr_sku
  admin_enabled       = false
}

resource "azurerm_role_assignment" "aks_acr_pull" {
  count                = var.enable_acr ? 1 : 0
  scope                = azurerm_container_registry.acr[0].id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_kubernetes_cluster.k8s.kubelet_identity[0].object_id
}

resource "azurerm_storage_account" "models" {
  count                           = var.enable_model_storage ? 1 : 0
  name                            = "vllmst${random_string.storage_suffix.result}"
  resource_group_name             = azurerm_resource_group.rg.name
  location                        = azurerm_resource_group.rg.location
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  allow_nested_items_to_be_public = false
  shared_access_key_enabled       = false
}

resource "azurerm_storage_container" "models" {
  count                 = var.enable_model_storage ? 1 : 0
  name                  = "models"
  storage_account_name  = azurerm_storage_account.models[0].name
  container_access_type = "private"
}

resource "azurerm_user_assigned_identity" "vllm_model_storage" {
  count               = var.enable_model_storage ? 1 : 0
  name                = "vllm-model-storage-${random_string.storage_suffix.result}"
  resource_group_name = azurerm_resource_group.rg.name
  location            = azurerm_resource_group.rg.location
}

resource "azurerm_role_assignment" "vllm_blob_reader" {
  count                = var.enable_model_storage ? 1 : 0
  scope                = azurerm_storage_account.models[0].id
  role_definition_name = "Storage Blob Data Reader"
  principal_id         = azurerm_user_assigned_identity.vllm_model_storage[0].principal_id
}

resource "azurerm_federated_identity_credential" "vllm_model_storage" {
  count               = var.enable_model_storage ? 1 : 0
  name                = "vllm-model-storage-fic"
  resource_group_name = azurerm_resource_group.rg.name
  audience            = ["api://AzureADTokenExchange"]
  issuer              = azurerm_kubernetes_cluster.k8s.oidc_issuer_url
  parent_id           = azurerm_user_assigned_identity.vllm_model_storage[0].id
  subject             = "system:serviceaccount:${var.model_storage_namespace}:${var.model_storage_service_account}"
}

resource "azurerm_kubernetes_cluster_node_pool" "gpu_node_pool" {
  name                  = "gpupool"
  kubernetes_cluster_id = azurerm_kubernetes_cluster.k8s.id
  vm_size               = "standard_nc4as_t4_v3"
  node_count            = 1

  node_labels = {
    "nvidia.com/gpu" = "present"
  }

  node_taints = ["nvidia.com/gpu=present:NoSchedule"]
}
