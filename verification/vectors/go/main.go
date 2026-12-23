// Command go checks the auditctl-central-v1 golden vectors without Python.
//
// It is written from the rules in docs/contracts/canonical-digests.md, uses only
// the standard library, and does its own JSON parsing: encoding/json accepts
// duplicate keys and silently replaces lone surrogates.
//
//	go run main.go ../auditctl-central-v1.json
package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"os"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"unicode/utf16"
	"unicode/utf8"
)

type number string // canonical spelling, integer or float
type object map[string]any

type parser struct {
	text string
	at   int
}

var numberShape = regexp.MustCompile(`^-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?`)

func (p *parser) space() {
	for p.at < len(p.text) && strings.IndexByte(" \t\r\n", p.text[p.at]) >= 0 {
		p.at++
	}
}

func (p *parser) take(token string) bool {
	if strings.HasPrefix(p.text[p.at:], token) {
		p.at += len(token)
		return true
	}
	return false
}

func parse(text string) (any, error) {
	if !utf8.ValidString(text) {
		return nil, errors.New("not UTF-8")
	}
	p := &parser{text: text}
	value, err := p.value()
	if err != nil {
		return nil, err
	}
	p.space()
	if p.at != len(text) {
		return nil, errors.New("trailing content")
	}
	return value, nil
}

func (p *parser) value() (any, error) {
	p.space()
	switch {
	case p.take("null"):
		return nil, nil
	case p.take("true"):
		return true, nil
	case p.take("false"):
		return false, nil
	case p.take("{"):
		result := object{}
		p.space()
		if p.take("}") {
			return result, nil
		}
		for {
			p.space()
			key, err := p.str()
			if err != nil {
				return nil, err
			}
			if _, seen := result[key]; seen {
				return nil, errors.New("duplicate key")
			}
			p.space()
			if !p.take(":") {
				return nil, errors.New("expected colon")
			}
			if result[key], err = p.value(); err != nil {
				return nil, err
			}
			p.space()
			if p.take("}") {
				return result, nil
			}
			if !p.take(",") {
				return nil, errors.New("expected comma")
			}
		}
	case p.take("["):
		result := []any{}
		p.space()
		if p.take("]") {
			return result, nil
		}
		for {
			item, err := p.value()
			if err != nil {
				return nil, err
			}
			result = append(result, item)
			p.space()
			if p.take("]") {
				return result, nil
			}
			if !p.take(",") {
				return nil, errors.New("expected comma")
			}
		}
	case strings.HasPrefix(p.text[p.at:], `"`):
		return p.str()
	}
	return p.num()
}

func (p *parser) num() (any, error) {
	shape := numberShape.FindString(p.text[p.at:])
	if shape == "" {
		return nil, errors.New("not a JSON value")
	}
	p.at += len(shape)
	if !strings.ContainsAny(shape, ".eE") {
		if shape == "-0" {
			shape = "0"
		}
		return number(shape), nil
	}
	float, err := strconv.ParseFloat(shape, 64)
	if err != nil || math.IsInf(float, 0) {
		return nil, errors.New("non-finite number")
	}
	return number(spellFloat(float)), nil
}

// spellFloat gives the shortest digits that read back as the same float64, in
// positional form for exponents -4 to 15 and otherwise with a signed exponent.
func spellFloat(float float64) string {
	scientific := strconv.FormatFloat(float, 'e', -1, 64)
	exponent, _ := strconv.Atoi(scientific[strings.IndexByte(scientific, 'e')+1:])
	if exponent < -4 || exponent >= 16 {
		return scientific
	}
	positional := strconv.FormatFloat(float, 'f', -1, 64)
	if !strings.Contains(positional, ".") {
		positional += ".0"
	}
	return positional
}

func (p *parser) hex4() (rune, error) {
	if p.at+4 > len(p.text) {
		return 0, errors.New("short escape")
	}
	unit, err := strconv.ParseUint(p.text[p.at:p.at+4], 16, 16)
	p.at += 4
	return rune(unit), err
}

func (p *parser) str() (string, error) {
	if !p.take(`"`) {
		return "", errors.New("expected string")
	}
	var out strings.Builder
	for p.at < len(p.text) {
		char := p.text[p.at]
		p.at++
		switch {
		case char == '"':
			return out.String(), nil
		case char < 0x20:
			return "", errors.New("raw control character")
		case char != '\\':
			out.WriteByte(char)
		default:
			if p.at >= len(p.text) {
				return "", errors.New("short escape")
			}
			escape := p.text[p.at]
			p.at++
			if index := strings.IndexByte(`"\/bfnrt`, escape); index >= 0 {
				out.WriteByte("\"\\/\b\f\n\r\t"[index])
				continue
			}
			if escape != 'u' {
				return "", errors.New("unknown escape")
			}
			unit, err := p.hex4()
			if err != nil {
				return "", err
			}
			if utf16.IsSurrogate(unit) {
				if !p.take(`\u`) {
					return "", errors.New("lone surrogate")
				}
				low, err := p.hex4()
				if err != nil {
					return "", err
				}
				if unit = utf16.DecodeRune(unit, low); unit == utf8.RuneError {
					return "", errors.New("lone surrogate")
				}
			}
			out.WriteRune(unit)
		}
	}
	return "", errors.New("unterminated string")
}

func canonical(out *strings.Builder, value any) {
	switch typed := value.(type) {
	case nil:
		out.WriteString("null")
	case bool:
		out.WriteString(strconv.FormatBool(typed))
	case number:
		out.WriteString(string(typed))
	case string:
		out.WriteByte('"')
		for _, char := range typed {
			if index := strings.IndexRune("\"\\\b\f\n\r\t", char); index >= 0 {
				out.WriteByte('\\')
				out.WriteByte(`"\bfnrt`[index])
			} else if char < 0x20 {
				fmt.Fprintf(out, `\u%04x`, char)
			} else {
				out.WriteRune(char)
			}
		}
		out.WriteByte('"')
	case []any:
		out.WriteByte('[')
		for index, item := range typed {
			if index > 0 {
				out.WriteByte(',')
			}
			canonical(out, item)
		}
		out.WriteByte(']')
	case object:
		keys := make([]string, 0, len(typed))
		for key := range typed {
			keys = append(keys, key)
		}
		sort.Strings(keys) // UTF-8 byte order is code point order
		out.WriteByte('{')
		for index, key := range keys {
			if index > 0 {
				out.WriteByte(',')
			}
			canonical(out, key)
			out.WriteByte(':')
			canonical(out, typed[key])
		}
		out.WriteByte('}')
	}
}

func spell(value any) string {
	var out strings.Builder
	canonical(&out, value)
	return out.String()
}

func digest(text string) string {
	sum := sha256.Sum256([]byte(text))
	return hex.EncodeToString(sum[:])
}

var envelope = []string{
	"event_id", "schema_version", "record_class", "origin_stream_id", "origin_seq",
	"event_type", "runtime_session_id", "occurred_at", "basis_revision",
	"correlation_id", "causation_id", "payload", "payload_sha256",
}

type digests struct{ payload, payloadSHA, recordSHA string }

// verify returns empty digests for a legacy record, which never had any.
func verify(line string) (digests, error) {
	value, err := parse(line)
	if err != nil {
		return digests{}, err
	}
	event, ok := value.(object)
	if !ok {
		return digests{}, errors.New("not an object")
	}
	record, present := object{}, 0
	for _, field := range envelope {
		if held, found := event[field]; found {
			record[field] = held
			present++
		}
	}
	if present == 0 {
		return digests{}, nil
	}
	if present != len(envelope) {
		return digests{}, errors.New("incomplete envelope")
	}
	if event["schema_version"] != number("1") {
		return digests{}, errors.New("unsupported schema version")
	}
	if event["record_class"] != "observation" && event["record_class"] != "decision" {
		return digests{}, errors.New("unsupported record class")
	}
	projection := object{}
	for _, field := range []string{"summary", "detail", "refs", "source", "metadata"} {
		projection[field] = event[field]
	}
	payload := spell(event["payload"])
	if payload != spell(projection) {
		return digests{}, errors.New("payload differs from event fields")
	}
	payloadSHA := digest(payload)
	if event["payload_sha256"] != payloadSHA {
		return digests{}, errors.New("payload digest")
	}
	record["actor"] = event["actor"]
	record["producer_created_at"] = event["created_at"]
	return digests{payload, payloadSHA, digest(spell(record))}, nil
}

type vector struct {
	Name          string  `json:"name"`
	Line          string  `json:"line"`
	RawLineSHA    string  `json:"raw_line_sha256"`
	Payload       *string `json:"canonical_payload"`
	PayloadSHA    *string `json:"payload_sha256"`
	RecordSHA     *string `json:"record_sha256"`
	SameRecordAs  string  `json:"same_record_as"`
	DiffersFrom   string  `json:"differs_from"`
	RefusalReason string  `json:"reason"`
}

func text(value *string) string {
	if value == nil {
		return ""
	}
	return *value
}

func main() {
	if len(os.Args) != 2 {
		fmt.Fprintln(os.Stderr, "usage: main <vectors.json>")
		os.Exit(2)
	}
	raw, err := os.ReadFile(os.Args[1])
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(2)
	}
	var file struct {
		Schema  string   `json:"schema_version"`
		Domain  string   `json:"digest_domain"`
		Records []vector `json:"records"`
		Refused []vector `json:"refused"`
	}
	if err := json.Unmarshal(raw, &file); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(2)
	}
	failures := 0
	fail := func(name, format string, args ...any) {
		failures++
		fmt.Printf("FAIL %s: %s\n", name, fmt.Sprintf(format, args...))
	}
	if file.Schema != "auditctl-golden-vectors/v1" || file.Domain != "auditctl-central-v1" ||
		len(file.Records) == 0 || len(file.Refused) == 0 {
		fail("file", "unsupported or empty vector file")
	}
	computed := map[string]string{}
	for _, item := range file.Records {
		got, err := verify(item.Line)
		if err != nil {
			fail(item.Name, "refused: %v", err)
			continue
		}
		computed[item.Name] = got.recordSHA
		want := digests{text(item.Payload), text(item.PayloadSHA), text(item.RecordSHA)}
		if got != want {
			fail(item.Name, "got %+v, want %+v", got, want)
		}
		if digest(item.Line+"\n") != item.RawLineSHA {
			fail(item.Name, "raw line digest differs")
		}
		if item.SameRecordAs != "" && got.recordSHA != computed[item.SameRecordAs] {
			fail(item.Name, "record digest should equal %s", item.SameRecordAs)
		}
		if item.DiffersFrom != "" && got.recordSHA == computed[item.DiffersFrom] {
			fail(item.Name, "record digest should differ from %s", item.DiffersFrom)
		}
	}
	for _, item := range file.Refused {
		if _, err := verify(item.Line); err == nil || err.Error() != item.RefusalReason {
			fail(item.Name, "got %v, want refusal: %s", err, item.RefusalReason)
		}
	}
	fmt.Printf("%d record and %d refusal vectors, %d failures\n",
		len(file.Records), len(file.Refused), failures)
	if failures > 0 {
		os.Exit(1)
	}
}
