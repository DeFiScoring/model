//go:build race

package githubsnapshot

// slow stretches time limits under the race detector.
const slow = 8
