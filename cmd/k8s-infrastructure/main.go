package main

import (
	"os"

	"github.com/stanimirivanov/k8s-infrastructure/internal/cli"
)

func main() { os.Exit(cli.Run(os.Args[1:], os.Stdout, os.Stderr, cli.Operations{})) }
