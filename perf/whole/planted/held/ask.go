// Asks ten questions, one after the other, through Go's own network code.
package main

import (
	"fmt"
	"io"
	"net/http"
	"os"
)

func main() {
	n := 0
	for i := 0; i < 10; i++ {
		r, err := http.Get("http://127.0.0.1:" + os.Args[1] + "/wait/70")
		if err != nil {
			panic(err)
		}
		b, _ := io.ReadAll(r.Body)
		r.Body.Close()
		n += len(b)
	}
	fmt.Println(n)
}
