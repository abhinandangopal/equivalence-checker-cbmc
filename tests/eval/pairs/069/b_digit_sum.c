int digit_sum(int v0_n)
{
  int v1_s = 0;
  if (!(0 > v0_n))
  {
  }
  else
    v0_n = -v0_n;
  while (0 < v0_n)
  {
    v1_s = (v0_n % 10) + v1_s;
    v0_n = v0_n / 10;
  }

  return v1_s;
}


