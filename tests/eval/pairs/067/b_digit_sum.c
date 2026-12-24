int digit_sum(int n)
{
  int s = 0;
  if (0 > n)
    n = -n;
  while (0 < n)
  {
    s = (n % 10) + s;
    n = n / 10;
  }

  return s;
}


