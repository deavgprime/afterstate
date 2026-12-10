//go:build linux

package adapter

import (
	"bytes"
	"encoding/hex"
	"github.com/deavgprime/afterstate/audit"
)

func validHex(s string, n int) bool {
	if len(s) != n {
		return false
	}
	_, err := hex.DecodeString(s)
	return err == nil
}

// ContractFromFile applies the same strict field rules as imported evidence.
func ContractFromFile(b []byte) (audit.Contract, error) {
	var c audit.Contract
	if audit.DecodeStrict(bytes.NewReader(b), &c) != nil {
		return c, audit.ErrInvalid
	}
	return c, c.Validate()
}
