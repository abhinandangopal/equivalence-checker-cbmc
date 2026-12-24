int factorial(int n)
{
  int r = 1;
  int i;
  if ((n < 0) || (n > 12))
    return -1;
  {
    i = 2;
    while (i <= n)
    {
      r = r * i;
      i++;
    }

  }
  return r;
}


