package main

import (
	"fmt"
	"strings"
)

func fib(n uint32) uint64 {
	if n < 2 {
		return uint64(n)
	}
	return fib(n-1) + fib(n-2)
}
func gcd(a, b uint32) uint32 {
	for b != 0 {
		r := a % b
		a = b
		b = r
	}
	return a
}
func strOnce() uint64 {
	joined := strings.Join(strings.Split("alpha,beta,gamma", ","), "-")
	replaced := strings.ReplaceAll(joined, "-", ":")
	return uint64(len(replaced))
}
func arrOnce() uint64 {
	src := []uint32{1, 2, 3, 4}
	dst := []uint32{0, 0, 0, 0}
	var total uint64
	for i := 0; i < 4; i++ {
		dst[i] = src[i]
		total += uint64(dst[i])
	}
	for i := 0; i < 4; i++ {
		dst[i] = 5
		total += uint64(dst[i])
	}
	return total
}
func main() {
	var s1 uint64
	for i := uint64(0); i < 20000000; i++ {
		s1 += i
	}
	fmt.Println(s1)
	arr := []uint32{1, 2, 3, 4, 5, 6, 7, 8}
	var s2 uint64
	for i := 0; i < 200000; i++ {
		for _, v := range arr {
			s2 += uint64(v)
		}
	}
	fmt.Println(s2)
	text := "the quick brown fox jumps over the lazy dog"
	var s3 uint64
	for i := 0; i < 200000; i++ {
		s3 += uint64(strings.Index(text, "lazy"))
	}
	fmt.Println(s3)
	var s4 uint32
	for i := uint32(0); i < 300000; i++ {
		s4 += gcd(143+i, 750)
	}
	fmt.Println(s4)
	fmt.Println(fib(28))
	var s5 uint64
	for i := 0; i < 10000; i++ {
		s5 += strOnce()
	}
	fmt.Println(s5)
	var s6 uint64
	for i := 0; i < 10000; i++ {
		s6 += arrOnce()
	}
	fmt.Println(s6)
}
