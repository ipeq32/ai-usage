// Tests only: a compiled stand-in for Antigravity's language server on macOS (a renamed Python
// could re-exec under another executable path). It takes its CSRF token the way current hub
// launchers hand it to the app's server, from ANTIGRAVITY_SERVER_CSRF_TOKEN (or from --csrf_token),
// listens on 127.0.0.1:$STAND_IN_PORT and answers GetUserStatus and RetrieveUserQuotaSummary with
// the files stand_in.py --dump wrote to $STAND_IN_FIXTURES, only when the X-Codeium-Csrf-Token
// header carries that token. Every request is logged to $STAND_IN_LOG.
package main

import (
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"strings"
)

func main() {
	token := os.Getenv("ANTIGRAVITY_SERVER_CSRF_TOKEN")
	for i, arg := range os.Args {
		if arg == "--csrf_token" && i+1 < len(os.Args) {
			token = os.Args[i+1]
		}
	}
	fixtures, port, logPath := os.Getenv("STAND_IN_FIXTURES"), os.Getenv("STAND_IN_PORT"), os.Getenv("STAND_IN_LOG")
	files := map[string]string{"GetUserStatus": "status.json", "RetrieveUserQuotaSummary": "summary.json"}
	http.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		method := r.URL.Path[strings.LastIndex(r.URL.Path, "/")+1:]
		ok := token != "" && r.Header.Get("X-Codeium-Csrf-Token") == token
		if log, err := os.OpenFile(logPath, os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o600); err == nil {
			state := "WRONG"
			if ok {
				state = "ok"
			}
			fmt.Fprintf(log, "%s token=%s\n", method, state)
			log.Close()
		}
		name, known := files[method]
		if !ok {
			w.WriteHeader(http.StatusForbidden)
			return
		}
		if !known {
			w.WriteHeader(http.StatusNotFound)
			return
		}
		data, err := os.ReadFile(filepath.Join(fixtures, name))
		if err != nil {
			w.WriteHeader(http.StatusInternalServerError)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		w.Write(data)
	})
	if err := http.ListenAndServe("127.0.0.1:"+port, nil); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
