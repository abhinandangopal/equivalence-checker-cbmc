int factorial(int n)
{
  int r = 1;
  int i;
  if (!((n < 0) || (n > 12)))
  {
  }
  else
    return -1;
  for (i = 2; i <= n; i++)
    r = r * i;

  return r;
}


