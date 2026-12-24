int is_prime(int n)
{
  int d;
  if (n < 2)
    return 0;
  {
    d = 2;
    while ((d * d) <= n)
    {
      if ((n % d) == 0)
        return 0;
      d++;
    }

  }
  return 1;
}


