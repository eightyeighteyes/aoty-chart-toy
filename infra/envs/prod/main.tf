terraform {
  required_version = ">= 1.7"

  backend "s3" {
    bucket         = "kamp-site-tfstate"
    key            = "aoty/prod/terraform.tfstate"
    region         = "us-east-1"
    dynamodb_table = "kamp-site-tfstate-lock"
    encrypt        = true
  }

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.0"
    }
  }
}

provider "aws" {
  region = "us-east-1"

  default_tags {
    tags = {
      Project     = "kamp-aoty"
      Environment = "prod"
      ManagedBy   = "terraform"
      Repo        = "aoty-chart-toy"
    }
  }
}

module "stack" {
  source = "../../modules/stack"

  environment                   = "prod"
  base_path                     = "/toys/aoty/"
  cloudfront_distribution_arn   = "arn:aws:cloudfront::424416271636:distribution/EU1A3HSUCEQS9" # kamp.fm
  albums_point_in_time_recovery = true
  alarms                        = "full" # AOTY-27; the ten of AOTY-171 (F1), and the metrics they read
  # The execute-api lock (AOTY-26): user routes need kamp.fm's origin secret. Turned on after
  # staging's lock checked out on 2026-11-24 (infra/README.md, "Guardrails").
  enforce_origin = true
  # Group writes (AOTY-48), on once sessions could be revoked (AOTY-57, AOTY-62).
  group_writes = true
  # MusicBrainz clients at once (AOTY-154): raised by hand to 2/4/8 on 2026-12-20, parked at 4.
  mb_concurrency = 4
}

# Same shape as staging; kamp-site reads data.terraform_remote_state.<x>.outputs.stack.<name>.
output "stack" {
  value = module.stack
}
