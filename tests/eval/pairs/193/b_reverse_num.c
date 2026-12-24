int reverse_num(int n)
{
  int r = 0;
  if (!((n < 0) || (n > 99999)))
  {
  }
  else
    return -1;
  while (n > 0)
  {
    r = (r * 10) + (n % 10);
    n = n / 10;
  }

  return r;
}


