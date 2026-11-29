resource "random_password" "phoenix_db" {
  length           = 24
  special          = true
  override_special = "-_."
}

locals {
  phoenix_db_password = var.phoenix_db_password != "" ? var.phoenix_db_password : random_password.phoenix_db.result
}

resource "google_sql_database_instance" "main" {
  name             = "envoy-ai-gw-db-${random_id.bucket_prefix.hex}"
  database_version = "POSTGRES_16"
  region           = var.region

  settings {
    tier = "db-custom-2-7680"

    ip_configuration {
      ssl_mode = "ENCRYPTED_ONLY"
    }

    backup_configuration {
      enabled = true
    }
  }

  deletion_protection = var.deletion_protection
}

resource "google_sql_database" "phoenix_db" {
  name            = "phoenix"
  instance        = google_sql_database_instance.main.name
  deletion_policy = "ABANDON"
}

resource "google_sql_user" "phoenix_user" {
  name            = "phoenix"
  instance        = google_sql_database_instance.main.name
  password        = local.phoenix_db_password
  deletion_policy = "ABANDON"
}
