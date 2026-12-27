//go:build race

package planning

// slow stretches time limits under the race detector.
const slow = 10
