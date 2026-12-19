def fib(n: int) -> int:
    return n if n < 2 else fib(n - 1) + fib(n - 2)

def gcd(a: int, b: int) -> int:
    while b:
        a, b = b, a % b
    return a

def str_once() -> int:
    return len("-".join("alpha,beta,gamma".split(",")).replace("-", ":"))

def arr_once() -> int:
    src = [1, 2, 3, 4]
    dst = [0, 0, 0, 0]
    total = 0
    for i in range(4):
        dst[i] = src[i]
        total += dst[i]
    for i in range(4):
        dst[i] = 5
        total += dst[i]
    return total

def main() -> None:
    s1 = 0
    for i in range(20000000):
        s1 += i
    print(s1)
    arr = (1, 2, 3, 4, 5, 6, 7, 8)
    s2 = 0
    for _ in range(200000):
        for v in arr:
            s2 += v
    print(s2)
    text = "the quick brown fox jumps over the lazy dog"
    s3 = 0
    for _ in range(200000):
        s3 += text.find("lazy")
    print(s3)
    s4 = 0
    for i in range(300000):
        s4 = (s4 + gcd(143 + i, 750)) & 0xFFFFFFFF
    print(s4)
    print(fib(28))
    s5 = 0
    for _ in range(10000):
        s5 += str_once()
    print(s5)
    s6 = 0
    for _ in range(10000):
        s6 += arr_once()
    print(s6)

main()
