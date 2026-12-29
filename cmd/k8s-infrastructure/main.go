package main

import (
	"os"

	"github.com/stanimirivanov/k8s-infrastructure/internal/cli"
	"github.com/stanimirivanov/k8s-infrastructure/internal/disposable"
)

func main() {
	os.Exit(cli.Run(os.Args[1:], os.Stdout, os.Stderr, cli.Operations{Preview: disposable.Preview, Preflight: disposable.Preflight}))
}
