int digit_sum(int n)
{
  int s = 0;
  if (!(n < 0))
  {
  }
  else
    n = -n;
  while (n > 0)
  {
    s = s + (n % 10);
    n = n / 10;
  }

  return s;
}


