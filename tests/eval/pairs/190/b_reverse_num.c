int reverse_num(int v0_n)
{
  int v1_r = 0;
  if ((v0_n < 0) || (v0_n > 99999))
    return -1;
  while (v0_n > 0)
  {
    v1_r = (v1_r * 10) + (v0_n % 10);
    v0_n = v0_n / 10;
  }

  return v1_r;
}


