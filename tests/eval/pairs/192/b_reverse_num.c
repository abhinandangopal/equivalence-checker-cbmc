int reverse_num(int n)
{
  int r = 0;
  if ((0 > n) || (99999 < n))
    return -1;
  while (0 < n)
  {
    r = (n % 10) + (10 * r);
    n = n / 10;
  }

  return r;
}


