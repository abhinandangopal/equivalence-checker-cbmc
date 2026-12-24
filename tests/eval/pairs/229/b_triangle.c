int triangle(int v0_a, int v1_b, int v2_c)
{
  if (((v0_a <= 0) || (v1_b <= 0)) || (v2_c <= 0))
    return 0;
  if ((((v0_a + v1_b) <= v2_c) || ((v0_a + v2_c) <= v1_b)) || ((v1_b + v2_c) <= v0_a))
    return 0;
  if ((v0_a == v1_b) && (v1_b == v2_c))
    return 3;
  if (((v0_a == v1_b) || (v1_b == v2_c)) || (v0_a == v2_c))
    return 2;
  return 1;
}


