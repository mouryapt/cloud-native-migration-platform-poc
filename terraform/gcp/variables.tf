variable "project_id" {
  description = "GCP Project ID"
  type        = string
  default     = "cloud-native-migration-poc"
}

variable "region" {
  description = "GCP region for the GKE cluster"
  type        = string
  default     = "europe-west2"
}

variable "cluster_name" {
  description = "Name of the GKE cluster"
  type        = string
  default     = "cloud-native-migration-gke"
}

variable "environment" {
  description = "Deployment environment"
  type        = string
  default     = "production"
}

variable "subnet_cidr" {
  description = "CIDR block for the main subnet"
  type        = string
  default     = "10.1.0.0/20"
}

variable "pods_cidr" {
  description = "Secondary CIDR range for GKE pods"
  type        = string
  default     = "10.2.0.0/16"
}

variable "services_cidr" {
  description = "Secondary CIDR range for GKE services"
  type        = string
  default     = "10.3.0.0/20"
}

variable "master_ipv4_cidr_block" {
  description = "CIDR block for GKE master network"
  type        = string
  default     = "172.16.0.0/28"
}

variable "node_machine_type" {
  description = "Machine type for GKE nodes"
  type        = string
  default     = "e2-standard-4"
}

variable "node_count" {
  description = "Number of nodes per zone"
  type        = number
  default     = 1
}

variable "node_min_count" {
  description = "Minimum number of nodes per zone for autoscaling"
  type        = number
  default     = 1
}

variable "node_max_count" {
  description = "Maximum number of nodes per zone for autoscaling"
  type        = number
  default     = 5
}

variable "node_disk_size_gb" {
  description = "Disk size in GB for GKE nodes"
  type        = number
  default     = 100
}

variable "storage_location" {
  description = "Location for Cloud Storage bucket"
  type        = string
  default     = "EU"
}

variable "labels" {
  description = "Additional labels to apply to GCP resources"
  type        = map(string)
  default = {
    project    = "cloud-native-migration"
    managed_by = "terraform"
  }
}
