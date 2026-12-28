module github.com/DeFiScoring/model/native/go

go 1.27.5

require (
	github.com/DeFiScoring/model/contracts v0.0.0
	github.com/dlclark/regexp2 v1.12.0
	github.com/mattn/go-sqlite3 v1.14.55
	github.com/tree-sitter/go-tree-sitter v0.25.0
	github.com/tree-sitter/tree-sitter-javascript v0.25.0
	github.com/tree-sitter/tree-sitter-python v0.25.0
	github.com/tree-sitter/tree-sitter-rust v0.24.2
	github.com/tree-sitter/tree-sitter-typescript v0.23.2
	golang.org/x/text v0.45.0
)

require github.com/mattn/go-pointer v0.0.1 // indirect

replace github.com/DeFiScoring/model/contracts => ../../contracts
