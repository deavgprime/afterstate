package audit

import (
	"bytes"
	"encoding/json"
	"io"
	"reflect"
	"strings"
	"unicode/utf8"
)

const MaxDocumentBytes = 1 << 20

// DecodeEvidence rejects ambiguous JSON before evaluating its semantic validity.
func DecodeEvidence(r io.Reader) (Evidence, error) {
	var e Evidence
	if err := DecodeStrict(r, &e); err != nil {
		return e, err
	}
	return e, e.Validate()
}

// DecodeStrict decodes a closed struct schema. All fields without omitempty are
// required. Null, duplicate keys, non-exact field names and unbounded values fail.
// U+FFFD is excluded so malformed surrogate escapes cannot normalize silently.
func DecodeStrict(r io.Reader, target any) error {
	t := reflect.TypeOf(target)
	if t == nil || t.Kind() != reflect.Pointer || reflect.ValueOf(target).IsNil() || t.Elem().Kind() != reflect.Struct {
		return ErrInvalid
	}
	b, err := io.ReadAll(io.LimitReader(r, MaxDocumentBytes+1))
	if err != nil || len(b) > MaxDocumentBytes || !utf8.Valid(b) {
		return ErrInvalid
	}
	d := json.NewDecoder(bytes.NewReader(b))
	d.UseNumber()
	if err := shape(d, t.Elem(), 0); err != nil {
		return ErrInvalid
	}
	if _, err := d.Token(); err != io.EOF {
		return ErrInvalid
	}
	d = json.NewDecoder(bytes.NewReader(b))
	d.DisallowUnknownFields()
	if err := d.Decode(target); err != nil {
		return ErrInvalid
	}
	return nil
}

func shape(d *json.Decoder, t reflect.Type, depth int) error {
	if depth > 32 {
		return ErrInvalid
	}
	token, err := d.Token()
	if err != nil || token == nil {
		return ErrInvalid
	}
	switch t.Kind() {
	case reflect.Struct:
		if token != json.Delim('{') {
			return ErrInvalid
		}
		fields := make(map[string]reflect.StructField)
		required := make(map[string]bool)
		for _, f := range reflect.VisibleFields(t) {
			tag := strings.Split(f.Tag.Get("json"), ",")
			if len(tag) == 0 || tag[0] == "" || tag[0] == "-" || !f.IsExported() {
				return ErrInvalid
			}
			fields[tag[0]] = f
			if len(tag) == 1 {
				required[tag[0]] = true
			}
		}
		seen := map[string]bool{}
		for d.More() {
			key, err := d.Token()
			if err != nil {
				return ErrInvalid
			}
			name, ok := key.(string)
			if !ok || seen[name] {
				return ErrInvalid
			}
			f, ok := fields[name]
			if !ok {
				return ErrInvalid
			}
			seen[name] = true
			delete(required, name)
			if err := shape(d, f.Type, depth+1); err != nil {
				return err
			}
		}
		if len(required) != 0 {
			return ErrInvalid
		}
		end, err := d.Token()
		if err != nil || end != json.Delim('}') {
			return ErrInvalid
		}
	case reflect.Slice:
		if token != json.Delim('[') {
			return ErrInvalid
		}
		count := 0
		for d.More() {
			count++
			if count > 256 {
				return ErrInvalid
			}
			if err := shape(d, t.Elem(), depth+1); err != nil {
				return err
			}
		}
		end, err := d.Token()
		if err != nil || end != json.Delim(']') {
			return ErrInvalid
		}
	case reflect.String:
		s, ok := token.(string)
		if !ok || len(s) > 4096 || strings.ContainsRune(s, utf8.RuneError) {
			return ErrInvalid
		}
	case reflect.Int:
		n, ok := token.(json.Number)
		if !ok {
			return ErrInvalid
		}
		v, err := n.Int64()
		if err != nil || v < 0 || v > 1<<30 {
			return ErrInvalid
		}
	case reflect.Bool:
		if _, ok := token.(bool); !ok {
			return ErrInvalid
		}
	default:
		return ErrInvalid
	}
	return nil
}
