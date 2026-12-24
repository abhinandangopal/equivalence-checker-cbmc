int fib(int n)
{
  int a = 0;
  int b = 1;
  int i;
  if ((0 > n) || (40 < n))
    return -1;
  for (i = 0; n > i; i++)
  {
    int t = b + a;
    a = b;
    b = t;
  }

  return a;
}


