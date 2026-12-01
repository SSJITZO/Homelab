variable "pm_endpoint" {
  description = "Proxmox API URL"
  type        = string
}

variable "pm_api_token" {
  description = "Proxmox API token in the form user@realm!tokenname=secret"
  type        = string
  sensitive   = true
}

variable "ssh_public_key" {
  description = "Public SSH key installed for the ops user"
  type        = string
}
