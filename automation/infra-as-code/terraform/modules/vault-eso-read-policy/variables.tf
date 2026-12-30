variable "name" {
  type        = string
  description = "Existing or new ESO ACL policy name."
  validation {
    condition     = startswith(var.name, "eso-read-")
    error_message = "ESO policy names must start with eso-read-."
  }
}

variable "secret_paths" {
  type        = set(string)
  description = "Exact KV v2 paths relative to the secret mount; no prefixes or wildcards."
  validation {
    condition = length(var.secret_paths) > 0 && alltrue([
      for path in var.secret_paths : can(regex("^[a-zA-Z0-9_-]+(/[a-zA-Z0-9_-]+)+$", path))
    ])
    error_message = "Specify one or more exact slash-separated KV paths."
  }
}
