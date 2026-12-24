int is_prime(int n)
{
  int d;
  if (!(n < 2))
  {
  }
  else
    return 0;
  for (d = 2; (d * d) <= n; d++)
  {
    if (!((n % d) == 0))
    {
    }
    else
      return 0;
  }

  return 1;
}


