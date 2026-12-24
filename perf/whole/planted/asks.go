// One answer of 150 ms, a pause of 200 ms, then two answers at once, of 50 and 300 ms.
package main

import (
	"fmt"
	"io"
	"net/http"
	"os"
	"sync"
	"time"
)

func fetch(u string) int {
	r, err := http.Get(u)
	if err != nil {
		panic(err)
	}
	defer r.Body.Close()
	b, _ := io.ReadAll(r.Body)
	return len(b)
}

func pause() {
	time.Sleep(200 * time.Millisecond)
}

func main() {
	u := "http://127.0.0.1:" + os.Args[1] + "/wait/"
	n := fetch(u + "150")
	pause()
	var w sync.WaitGroup
	for _, ms := range []string{"50", "300"} {
		w.Add(1)
		go func() {
			defer w.Done()
			fetch(u + ms)
		}()
	}
	w.Wait()
	fmt.Println(n)
}
