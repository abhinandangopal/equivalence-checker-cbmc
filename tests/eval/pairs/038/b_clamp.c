int clamp(int v2_x, int v1_l, int v0_h)
{
  if (v1_l > v0_h)
    return v1_l;
  if (v2_x < v1_l)
    return v1_l;
  if (v2_x > v0_h)
    return v0_h;
  return v2_x;
}


