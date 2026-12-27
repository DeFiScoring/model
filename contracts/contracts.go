// Package contracts offers the shared schemas and codes to Go programs from the files in this directory.
// Go can embed only files of its own module. Without this file each program would need a second copy of the schemas.
package contracts

import "embed"

// Files holds schemas/*.json and exit-codes.v1.json exactly as they are here.
//
//go:embed schemas/*.json exit-codes.v1.json
var Files embed.FS
