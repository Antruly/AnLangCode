public class All {
  static long fib(int n) { return n < 2 ? n : fib(n - 1) + fib(n - 2); }
  static int gcd(int a, int b) {
    while (b != 0) { int r = a % b; a = b; b = r; }
    return a;
  }
  static long strOnce() {
    String joined = String.join("-", "alpha,beta,gamma".split(","));
    return joined.replace('-', ':').length();
  }
  static long arrOnce() {
    int[] src = {1,2,3,4};
    int[] dst = {0,0,0,0};
    long total = 0;
    for (int i = 0; i < 4; ++i) { dst[i] = src[i]; total += dst[i]; }
    for (int i = 0; i < 4; ++i) { dst[i] = 5; total += dst[i]; }
    return total;
  }
  public static void main(String[] args) {
    long s1 = 0;
    for (long i = 0; i < 20000000L; ++i) s1 += i;
    System.out.println(s1);
    int[] arr = {1,2,3,4,5,6,7,8};
    long s2 = 0;
    for (long i = 0; i < 200000L; ++i)
      for (int j = 0; j < arr.length; ++j) s2 += arr[j];
    System.out.println(s2);
    String text = "the quick brown fox jumps over the lazy dog";
    long s3 = 0;
    for (long i = 0; i < 200000L; ++i) s3 += text.indexOf("lazy");
    System.out.println(s3);
    int s4 = 0;
    for (int i = 0; i < 300000; ++i) s4 += gcd(143 + i, 750);
    System.out.println(s4);
    System.out.println(fib(28));
    long s5 = 0;
    for (long i = 0; i < 10000L; ++i) s5 += strOnce();
    System.out.println(s5);
    long s6 = 0;
    for (long i = 0; i < 10000L; ++i) s6 += arrOnce();
    System.out.println(s6);
  }
}
