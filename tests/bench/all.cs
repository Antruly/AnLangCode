using System;

class All {
  static ulong Fib(uint n) { return n < 2 ? (ulong)n : Fib(n - 1) + Fib(n - 2); }
  static uint Gcd(uint a, uint b) {
    while (b != 0) { uint r = a % b; a = b; b = r; }
    return a;
  }
  static ulong StrOnce() {
    string joined = string.Join("-", "alpha,beta,gamma".Split(','));
    string replaced = joined.Replace('-', ':');
    return (ulong)replaced.Length;
  }
  static ulong ArrOnce() {
    uint[] src = {1,2,3,4};
    uint[] dst = {0,0,0,0};
    ulong total = 0;
    for (int i = 0; i < 4; ++i) { dst[i] = src[i]; total += dst[i]; }
    for (int i = 0; i < 4; ++i) { dst[i] = 5; total += dst[i]; }
    return total;
  }
  static void Main() {
    ulong s1 = 0;
    for (ulong i = 0; i < 20000000UL; ++i) s1 += i;
    Console.WriteLine(s1);
    uint[] arr = {1,2,3,4,5,6,7,8};
    ulong s2 = 0;
    for (ulong i = 0; i < 200000UL; ++i)
      for (int j = 0; j < arr.Length; ++j) s2 += arr[j];
    Console.WriteLine(s2);
    string text = "the quick brown fox jumps over the lazy dog";
    ulong s3 = 0;
    for (ulong i = 0; i < 200000UL; ++i) s3 += (ulong)text.IndexOf("lazy");
    Console.WriteLine(s3);
    uint s4 = 0;
    for (uint i = 0; i < 300000U; ++i) s4 += Gcd(143U + i, 750U);
    Console.WriteLine(s4);
    Console.WriteLine(Fib(28));
    ulong s5 = 0;
    for (ulong i = 0; i < 10000UL; ++i) s5 += StrOnce();
    Console.WriteLine(s5);
    ulong s6 = 0;
    for (ulong i = 0; i < 10000UL; ++i) s6 += ArrOnce();
    Console.WriteLine(s6);
  }
}
