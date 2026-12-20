variable "app_name" {
  type = string
}

variable "app_slug" {
  type = string
}

variable "launch_url" {
  type      = string
  sensitive = true
}

variable "redirect_uris" {
  type      = list(string)
  sensitive = true
}

variable "access_group" {
  type = string
}

variable "vault_path_prefix" {
  type    = string
  default = "infra"
}
