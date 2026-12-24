int factorial(int n)
{
  int r = 1;
  int i;
  if ((0 > n) || (12 < n))
    return -1;
  for (i = 2; n >= i; i++)
    r = i * r;

  return r;
}


