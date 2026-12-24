int power(int v0_b, int v1_e)
{
  int v3_r = 1;
  int v2_i;
  if ((((v1_e < 0) || (v1_e > 5)) || (v0_b < (-50))) || (v0_b > 50))
    return 0;
  for (v2_i = 0; v2_i < v1_e; v2_i++)
    v3_r = v3_r * v0_b;

  return v3_r;
}


