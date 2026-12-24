int leap_year(int v0_y)
{
  if (!(0 == (v0_y % 400)))
  {
  }
  else
    return 1;
  if (!(0 == (v0_y % 100)))
  {
  }
  else
    return 0;
  if (!(0 == (v0_y % 4)))
  {
  }
  else
    return 1;
  return 0;
}


