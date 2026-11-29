set default-list

export REGISTERED_KIND_WORKING_DIRECTORY := absolute_path(".")

# List the registered kind lifecycle with `just --list kind`
mod kind 'clusters/local-kind/registered-kind/mod.just'

alias register := kind::register
alias plan := kind::plan
alias apply := kind::apply
alias verify := kind::verify
alias bootstrap := kind::bootstrap
alias plan-destroy := kind::plan-destroy
alias destroy := kind::destroy
