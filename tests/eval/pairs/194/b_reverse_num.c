int reverse_num(int v0_n)
{
  int v1_r = 0;
  if (!((0 > v0_n) || (99999 < v0_n)))
  {
  }
  else
    return -1;
  while (0 < v0_n)
  {
    v1_r = (v0_n % 10) + (10 * v1_r);
    v0_n = v0_n / 10;
  }

  return v1_r;
}


