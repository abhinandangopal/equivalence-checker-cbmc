int fib(int n)
{
  int a = 0;
  int b = 1;
  int i;
  if ((n < 0) || (n > 40))
    return -1;
  {
    i = 0;
    while (i < n)
    {
      int t = a + b;
      a = b;
      b = t;
      i++;
    }

  }
  return a;
}


