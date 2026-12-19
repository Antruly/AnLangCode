package main
import ("encoding/json"; "fmt"; "os")
func main() {
  data, err := os.ReadFile("build/json_bench.json"); if err != nil { os.Exit(2) }
  ok := 0
  for i := 0; i < 100; i++ { if json.Valid(data) { ok++ } }
  fmt.Printf("%d\n%d\n", ok, len(data))
}
