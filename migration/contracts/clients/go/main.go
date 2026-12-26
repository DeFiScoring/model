// Command go checks the Go client against the shared vectors, and lets it talk to programs in other languages.
//
//	verify VECTORS | serve | call COMMAND INPUT DEADLINE_MS PROGRAM [ARG...]
package main

import (
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"reflect"
	"strconv"
	"time"

	"github.com/DeFiScoring/model/migration/contracts/clients/go/wire"
)

type document struct {
	Name, Text, Canonical, Digest, Base64 string
	Strict                                *string
}

type checker struct {
	folder        string
	checks, wrong int
}

func (c *checker) same(name string, got, want any) {
	c.checks++
	if !reflect.DeepEqual(got, want) {
		c.wrong++
		fmt.Println("differs:", name)
	}
}

func (c *checker) load(name string, into any) error {
	data, err := os.ReadFile(filepath.Join(c.folder, name+".v1.json"))
	if err != nil {
		return err
	}
	return json.Unmarshal(data, into)
}

func code(err error) string {
	var typed *wire.Error
	if errors.As(err, &typed) {
		return typed.Code
	}
	return ""
}

func (c *checker) documents() error {
	var f struct{ Accepted, Refused []document }
	if err := c.load("documents", &f); err != nil {
		return err
	}
	for _, d := range f.Accepted {
		v, err := wire.Parse([]byte(d.Text))
		if d.Strict != nil {
			c.same("document "+d.Name, code(err), *d.Strict)
			continue
		}
		text, _ := wire.Canonical(v)
		digest, _ := wire.Digest(v)
		c.same("document "+d.Name, []any{err, text, digest}, []any{nil, d.Canonical, d.Digest})
	}
	for _, d := range f.Refused {
		data, err := base64.StdEncoding.DecodeString(d.Base64)
		if err != nil {
			return err
		}
		_, err = wire.Parse(data)
		c.same("document "+d.Name, code(err), *d.Strict)
	}
	return nil
}

func (c *checker) texts() error {
	var times struct {
		Cases []struct {
			Text   string
			Millis *int64
		}
	}
	var exact struct {
		Cases []struct {
			Text    string
			Integer bool `json:"integer_string"`
			Decimal bool `json:"decimal_string"`
			Uint256 bool
		}
	}
	if err := errors.Join(c.load("times", &times), c.load("exact", &exact)); err != nil {
		return err
	}
	for _, t := range times.Cases {
		ms, err := wire.UTCMillis(t.Text)
		if t.Millis == nil {
			c.same("time "+t.Text, err != nil, true)
		} else {
			c.same("time "+t.Text, ms, *t.Millis)
		}
	}
	for _, e := range exact.Cases {
		c.same("amount "+e.Text, []bool{wire.IsInteger(e.Text), wire.IsDecimal(e.Text), wire.IsUint256(e.Text)}, []bool{e.Integer, e.Decimal, e.Uint256})
	}
	return nil
}

func (c *checker) messages() error {
	type signed struct {
		Type string `json:"payload_type"`
		PAE  []byte `json:"pae_base64"`
	}
	var signatures struct {
		signed
		Other signed `json:"other_type"`
		Cases []struct {
			signed
			Statement json.RawMessage
		}
	}
	var messages struct {
		Cases []struct {
			Message, Name string
			Value         json.RawMessage
			Problems      []string
		}
	}
	if err := errors.Join(c.load("signatures", &signatures), c.load("messages", &messages)); err != nil {
		return err
	}
	var last string
	for _, s := range signatures.Cases {
		v, err := wire.Parse(s.Statement)
		if err != nil {
			return err
		}
		last, _ = wire.Canonical(v)
		c.same("signed bytes", wire.PAE(signatures.Type, []byte(last)), s.PAE)
	}
	c.same("signed bytes of another type", wire.PAE(signatures.Other.Type, []byte(last)), signatures.Other.PAE)
	for _, m := range messages.Cases {
		v, err := wire.Parse(m.Value)
		c.same("message "+m.Message+" "+m.Name, err == nil && wire.IsMessage(m.Message, v), len(m.Problems) == 0)
	}
	return nil
}

func answer(command string, input any) (any, error) {
	fields, _ := input.(map[string]any)
	switch command {
	case "echo":
		return input, nil
	case "canonical.digest":
		text, ok := fields["text"].(string)
		if !ok {
			return nil, wire.Fail("usage", "text_required")
		}
		v, err := wire.Parse([]byte(text))
		if err != nil {
			return nil, err
		}
		out, err := wire.Canonical(v)
		return map[string]any{"canonical": out, "digest": wire.SHA256([]byte(out))}, err
	case "refuse":
		return nil, wire.Fail("refused", "not_allowed")
	case "wait":
		ms, _ := fields["ms"].(int64)
		time.Sleep(time.Duration(ms) * time.Millisecond)
		return nil, nil
	}
	return nil, wire.Fail("usage", "unknown_command")
}

func run(args []string) error {
	switch {
	case len(args) == 2 && args[0] == "verify":
		c := &checker{folder: args[1]}
		if err := errors.Join(c.documents(), c.texts(), c.messages()); err != nil {
			return err
		}
		fmt.Printf("go: %d checks, %d differ\n", c.checks, c.wrong)
		if c.wrong > 0 {
			return wire.Fail("failed", "vectors_differ")
		}
		return nil
	case len(args) == 1 && args[0] == "serve":
		return wire.Serve(os.Stdin, os.Stdout, answer)
	case len(args) >= 5 && args[0] == "call":
		input, err := wire.Parse([]byte(args[2]))
		if err != nil {
			return err
		}
		ms, err := strconv.Atoi(args[3])
		if err != nil {
			return wire.Fail("usage", "bad_deadline")
		}
		output, err := wire.Call(args[4], args[5:], []string{"PATH=" + os.Getenv("PATH")}, "/", args[1], nil, input, time.Duration(ms)*time.Millisecond)
		if err != nil {
			return err
		}
		text, err := wire.Canonical(output)
		fmt.Println(text)
		return err
	}
	return wire.Fail("usage", "usage")
}

func main() {
	if err := run(os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, err)
		var typed *wire.Error
		if errors.As(err, &typed) {
			os.Exit(wire.Exits[typed.Kind])
		}
		os.Exit(wire.Exits["internal"])
	}
}
