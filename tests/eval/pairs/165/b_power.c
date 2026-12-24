int power(int v0_b, int v1_e)
{
  int v3_r = 1;
  int v2_i;
  if (!((((0 > v1_e) || (5 < v1_e)) || ((-50) > v0_b)) || (50 < v0_b)))
  {
  }
  else
    return 0;
  {
    v2_i = 0;
    while (v1_e > v2_i)
    {
      v3_r = v0_b * v3_r;
      v2_i++;
    }

  }
  return v3_r;
}


