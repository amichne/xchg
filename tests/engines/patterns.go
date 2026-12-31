// Reads the accepted rows of conformance/patterns.json with Go's RE2 and prints its answers.
//
// Usage: go run patterns.go <patterns.json>
//
// The grammar uses lookahead, which RE2 does not have, so Go does not judge the rejected rows.
package main

import (
	"encoding/json"
	"log"
	"os"
	"regexp"
)

type row struct {
	Pattern string   `json:"pattern"`
	Found   []string `json:"found"`
	Absent  []string `json:"absent"`
}

func main() {
	data, err := os.ReadFile(os.Args[1])
	if err != nil {
		log.Fatal(err)
	}
	var table struct {
		Accepted []row `json:"accepted"`
	}
	if err := json.Unmarshal(data, &table); err != nil {
		log.Fatal(err)
	}
	answers := map[string][]string{"accepted": {}, "found": {}, "absent": {}}
	for _, item := range table.Accepted {
		pattern, err := regexp.Compile(item.Pattern)
		if err != nil {
			continue
		}
		answers["accepted"] = append(answers["accepted"], item.Pattern)
		for _, text := range item.Found {
			if pattern.MatchString(text) {
				answers["found"] = append(answers["found"], text)
			}
		}
		for _, text := range item.Absent {
			if !pattern.MatchString(text) {
				answers["absent"] = append(answers["absent"], text)
			}
		}
	}
	if err := json.NewEncoder(os.Stdout).Encode(answers); err != nil {
		log.Fatal(err)
	}
}
